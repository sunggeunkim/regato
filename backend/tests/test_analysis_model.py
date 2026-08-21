"""The analysis model: which OpenAI model reads a transcript and picks the clips.

The module answers two questions and only one of them can refuse. Asking what a
job runs on is a question of fact - a manual job runs no analysis, a retired
model is still what analysed the job that recorded it. Asking whether a model
may be *chosen* is the question that says no, and only routes ask it.

See `docs/adr/0009-the-analysis-model-is-chosen-per-job.md`.
"""

import ast
import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app import analysis_model
from app.config import settings
from app.db_models import JobRecord, Project
from app.job_repository import create_job, get_job, update_job
from app.models import ClipSuggestion, StorySegment, StorySuggestion
from app.services import pipeline as pipeline_module
from app.services.pipeline import run_pipeline
from tests.test_transcript_reuse import (  # noqa: F401 - `world` is a fixture
    YOUTUBE_KEY,
    YOUTUBE_URL,
    _assert_completed,
    _deps,
    _project_via_api,
    CountingTranscriber,
    world,
)


def test_a_recorded_model_is_what_the_job_runs_on():
    assert analysis_model.for_job("gpt-5.4-nano", mode="ai") == "gpt-5.4-nano"


def test_a_job_with_nothing_recorded_runs_on_the_configured_model(monkeypatch):
    """A job made before the choice existed really did run on OPENAI_MODEL."""
    monkeypatch.setattr(settings, "openai_model", "gpt-from-the-deployment")

    assert analysis_model.for_job(None, mode="ai") == "gpt-from-the-deployment"


def test_a_manual_job_runs_on_no_model_at_all():
    """Manual mode never asks a model anything, so the question has no answer.

    Not the default one. This is also what keeps an empty column meaning one
    thing: a manual job and a pre-feature job look identical in the database,
    and the mode is what tells them apart.
    """
    assert analysis_model.for_job(None, mode="manual") is None
    assert analysis_model.for_job("gpt-5.4-nano", mode="manual") is None


def test_a_model_that_is_not_offered_is_refused_by_name():
    """The question that can say no, and the only one routes ask.

    Raised rather than returned, and with the wording here rather than at the
    call site, so it reads the same whether it was hit creating a job,
    retrying one, or saving a template.
    """
    with pytest.raises(ValueError) as refusal:
        analysis_model.require_offerable("gpt-4-vintage")

    assert "gpt-4-vintage" in str(refusal.value)


@pytest.mark.parametrize("offered", analysis_model.CATALOGUE, ids=lambda o: o.id)
def test_every_model_in_the_catalogue_may_be_chosen(offered):
    """Read off the catalogue rather than hardcoded, so retiring one entry
    does not leave a test asserting a model nobody offers any more."""
    analysis_model.require_offerable(offered.id)


def test_a_retired_model_is_still_what_analysed_the_job_that_recorded_it():
    """The two questions disagree about a retired model, deliberately.

    It may not be chosen again, but it is still the true answer to what
    analysed that job - which is what a job page two years old has to say.
    If the factual question refused, display would break on exactly the jobs
    whose record matters most.
    """
    retired = "gpt-4-vintage"

    with pytest.raises(ValueError):
        analysis_model.require_offerable(retired)

    assert analysis_model.for_job(retired, mode="ai") == retired


def test_the_catalogue_agrees_with_itself():
    """A default nothing offers would break the picker and nothing else here
    would notice."""
    ids = [offered.id for offered in analysis_model.CATALOGUE]

    assert analysis_model.DEFAULT in ids
    assert len(ids) == len(set(ids)), "two entries share an id"
    assert all(o.label and o.blurb for o in analysis_model.CATALOGUE)


# ===========================================================================
# The pipeline hands the job's analysis model to the analyzer
# ===========================================================================


class RecordingAnalyzer:
    """Answers like the real analyzer and remembers which model was asked."""

    def __init__(self):
        self.models: list[str | None] = []

    def _suggestion(self):
        return [
            ClipSuggestion(
                start_time=0.0, end_time=1.0, title="First Clip",
                description="One", virality_score=8, reasoning="Snappy",
            ),
        ]

    def analyze_transcript(self, transcript, system_prompt, min_dur, max_dur,
                           user_prompt, *, model):
        self.models.append(model)
        return self._suggestion()

    def analyze_scenes(self, scenes, transcript, system_prompt, min_dur, max_dur,
                       user_prompt, *, model):
        self.models.append(model)
        return self._suggestion()

    def analyze_story(self, transcript, system_prompt, min_dur, max_dur,
                      user_prompt, *, model):
        self.models.append(model)
        return [
            StorySuggestion(
                segments=[
                    StorySegment(start_time=0.0, end_time=1.0, description="One"),
                ],
                title="A Story", description="Told", virality_score=7,
                reasoning="Arc", narrative_arc="setup", transition="cut",
            ),
        ]


async def _job_running_on(db, job_id, model, *, mode="ai"):
    await create_job(
        db,
        job_id=job_id,
        user_id="alice",
        project_id="p_t1",
        source_type="youtube",
        source_url=YOUTUBE_URL,
        source_key=YOUTUBE_KEY,
        platforms="instagram",
        mode=mode,
        analysis_model=model,
    )
    await db.commit()


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_analyzer_is_asked_for_the_model_the_job_recorded(world, tmp_path):
    await _job_running_on(world, "job-ai", "gpt-5.4-nano")
    analyzer = RecordingAnalyzer()

    await run_pipeline("job-ai", YOUTUBE_URL, deps=_deps(tmp_path, analyzer=analyzer))

    await _assert_completed(world, "job-ai")
    assert analyzer.models == ["gpt-5.4-nano"]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_story_run_asks_for_the_model_the_job_recorded(world, tmp_path):
    """Story mode is its own call site, so it can drift from the other two."""
    await _job_running_on(world, "job-story", "gpt-5.4-nano", mode="story")
    analyzer = RecordingAnalyzer()

    await run_pipeline("job-story", YOUTUBE_URL, deps=_deps(tmp_path, analyzer=analyzer))

    await _assert_completed(world, "job-story")
    assert analyzer.models == ["gpt-5.4-nano"]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_scene_run_asks_for_the_model_the_job_recorded(world, tmp_path, monkeypatch):
    """The third and last call site. Scene detection itself is stubbed: this
    test is about which model the stage asks, not about finding scenes."""
    from app.services import scene_detector

    monkeypatch.setattr(
        scene_detector, "detect_scenes",
        lambda path, mode: [{"index": 0, "start_time": 0.0, "end_time": 2.0, "duration": 2.0}],
    )
    monkeypatch.setattr(
        scene_detector, "extract_scene_thumbnail",
        lambda video, at, out: out,
    )
    await _job_running_on(world, "job-scene", "gpt-5.4-nano", mode="scene")
    analyzer = RecordingAnalyzer()

    await run_pipeline("job-scene", YOUTUBE_URL, deps=_deps(tmp_path, analyzer=analyzer))

    await _assert_completed(world, "job-scene")
    assert analyzer.models == ["gpt-5.4-nano"]


# ===========================================================================
# Choosing one, through the API
# ===========================================================================


@pytest.fixture
def two_models(monkeypatch):
    """A catalogue holding a default and something else.

    Stubbed rather than read off the real list, because with one entry
    "recorded what was chosen" and "filled in the default" are the same
    assertion. These tests are about the rules, not about which models this
    app happens to offer this month.
    """
    catalogue = (
        analysis_model.Offered(id="model-quick", label="Quick", blurb="Cheap."),
        analysis_model.Offered(id="model-thorough", label="Thorough", blurb="Better."),
    )
    monkeypatch.setattr(analysis_model, "CATALOGUE", catalogue)
    monkeypatch.setattr(analysis_model, "DEFAULT", catalogue[0].id)
    return catalogue


@pytest.mark.asyncio
async def test_a_created_job_records_the_model_that_was_chosen(user_client, db, two_models):
    project_id = await _project_via_api(user_client, "Choosing")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=chosenmodel",
        "project_id": project_id,
        "analysis_model": "model-thorough",
    })

    assert res.status_code == 200, res.text
    job = await get_job(db, res.json()["job_id"])
    assert job.analysis_model == "model-thorough"


@pytest.mark.asyncio
async def test_a_model_nobody_offers_is_refused_before_a_job_exists(user_client, db, two_models):
    """Refused at the door, not at the analyze stage.

    Analysis runs after the download and the transcription, so a model this
    app cannot run would otherwise cost a whole video and a whole GPU pass
    before anything noticed.
    """
    project_id = await _project_via_api(user_client, "Refusing")
    before = len((await db.execute(select(JobRecord))).scalars().all())

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=badmodel",
        "project_id": project_id,
        "analysis_model": "model-invented",
    })

    assert res.status_code == 400
    assert "model-invented" in res.json()["detail"]
    after = len((await db.execute(select(JobRecord))).scalars().all())
    assert after == before, "a refused job was created anyway"


@pytest.mark.asyncio
async def test_a_job_created_without_choosing_still_records_a_model(user_client, db, two_models):
    """Nobody chose, so the default is recorded - written down, not left empty.

    An empty column has to keep meaning "made before the choice existed". If
    a route could leave it empty, empty would mean two things and neither
    could be told from the other.
    """
    project_id = await _project_via_api(user_client, "Unchosen")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=nochoice",
        "project_id": project_id,
    })

    assert res.status_code == 200, res.text
    job = await get_job(db, res.json()["job_id"])
    assert job.analysis_model == "model-quick"


@pytest.mark.asyncio
async def test_a_batch_records_a_model_on_every_job_it_makes(user_client, db, two_models):
    """Batch upload takes no settings at all, which is exactly how a route
    ends up leaving the column empty."""
    project_id = await _project_via_api(user_client, "Batching")

    res = await user_client.post("/api/jobs/batch", json={
        "project_id": project_id,
        "urls": [
            "https://www.youtube.com/watch?v=batchone",
            "https://www.youtube.com/watch?v=batchtwo",
        ],
    })

    assert res.status_code == 200, res.text
    for job_id in res.json()["job_ids"]:
        job = await get_job(db, job_id)
        assert job.analysis_model == "model-quick", f"{job_id} recorded nothing"


@pytest.mark.asyncio
async def test_a_manual_job_records_no_model(user_client, db, two_models):
    """Manual mode defines its own segments and asks no model anything, so
    there is nothing to record. Not the default - nothing."""
    project_id = await _project_via_api(user_client, "Manual")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=manualjob",
        "project_id": project_id,
        "mode": "manual",
        "manual_segments": json.dumps([{"start": 0, "end": 5}]),
    })

    assert res.status_code == 200, res.text
    job = await get_job(db, res.json()["job_id"])
    assert job.analysis_model is None


@pytest.mark.asyncio
async def test_the_catalogue_is_served_with_its_own_default(user_client, two_models):
    """The browser never names a model or a default of its own.

    Two catalogues that have to agree is one more than can be tested, and the
    one in the browser is the one nobody would test.
    """
    res = await user_client.get("/api/analysis-models")

    assert res.status_code == 200, res.text
    body = res.json()
    assert [m["id"] for m in body["models"]] == ["model-quick", "model-thorough"]
    assert body["default"] == "model-quick"
    assert all(m["label"] and m["blurb"] for m in body["models"])


# ===========================================================================
# Changing it on a job that already ran
# ===========================================================================


@pytest.fixture
def launches(monkeypatch):
    """Retry launches the pipeline in the background. These tests are about
    what retry records and whether it launches at all, not about the run."""
    launched: list[str] = []

    async def fake_run_pipeline(job_id, source, **kwargs):
        launched.append(job_id)
        with pipeline_module.running_pipeline(job_id):
            await asyncio.sleep(0)

    monkeypatch.setattr(pipeline_module, "run_pipeline", fake_run_pipeline)
    yield launched
    pipeline_module._live_pipelines.clear()
    pipeline_module._cancelled_jobs.clear()


async def _finished_job(db, job_id, *, recorded):
    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Rerun"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="youtube", source_url="https://youtube.com/watch?v=x",
        status="complete", platforms="instagram", mode="ai", title="A job",
        analysis_model=recorded,
    ))
    await db.commit()


@pytest.mark.asyncio
async def test_retrying_with_a_different_model_records_it_and_re_runs(
    user_client, db, two_models, launches,
):
    """Re-running a job in place is one behaviour; which recipe it re-runs
    with is a parameter of it, not a second route."""
    await _finished_job(db, "rerun-a", recorded="model-quick")

    res = await user_client.post(
        "/api/jobs/rerun-a/retry", json={"analysis_model": "model-thorough"}
    )

    assert res.status_code == 200, res.text
    assert launches == ["rerun-a"]
    await db.refresh(await get_job(db, "rerun-a"))
    job = await get_job(db, "rerun-a")
    assert job.analysis_model == "model-thorough"


@pytest.mark.asyncio
async def test_retrying_a_job_whose_model_is_gone_is_refused(
    user_client, db, two_models, launches,
):
    """Retry promises the same recipe. A model that has been switched off
    cannot deliver it, so it says so rather than quietly running something
    else - a different model picks different clips, and somebody who pressed
    Retry on a job they liked would have no way to find out why.
    """
    await _finished_job(db, "rerun-b", recorded="model-withdrawn")

    res = await user_client.post("/api/jobs/rerun-b/retry")

    assert res.status_code == 400
    assert "model-withdrawn" in res.json()["detail"]
    assert launches == [], "a job was re-run on a model nobody offers"


@pytest.mark.asyncio
async def test_a_retired_model_is_no_obstacle_when_a_new_one_is_chosen(
    user_client, db, two_models, launches,
):
    """The refusal above is about keeping a promise, not about the row being
    unusable. Choosing replaces it and the job runs."""
    await _finished_job(db, "rerun-c", recorded="model-withdrawn")

    res = await user_client.post(
        "/api/jobs/rerun-c/retry", json={"analysis_model": "model-quick"}
    )

    assert res.status_code == 200, res.text
    assert launches == ["rerun-c"]


@pytest.mark.asyncio
async def test_an_old_job_with_nothing_recorded_still_retries(
    user_client, db, two_models, launches,
):
    """A job predating the choice records nothing, which is not a retired
    model - it runs on the configured one, as it always did."""
    await _finished_job(db, "rerun-d", recorded=None)

    res = await user_client.post("/api/jobs/rerun-d/retry")

    assert res.status_code == 200, res.text
    assert launches == ["rerun-d"]


class CountingDownloader:
    """Counts downloads, so "this run did not download" is a fact about the
    run rather than an absence of evidence."""

    def __init__(self):
        self.calls: list[str] = []

    def download_video(self, url, output_path, job_id):
        self.calls.append(url)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"fake-video-bytes")
        return output_path, "Fake Title", len(b"fake-video-bytes")


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_trying_another_model_costs_no_download_and_no_transcription(
    world, tmp_path,
):
    """The whole point of changing the model on the *same* job.

    Neither stage is skipped by number: each asks whether its own output is
    already there, which is what keeps this from getting out of step with what
    is actually on disk.

    The download is held up by one check and the transcription by two - the
    job's own transcript, and failing that the stored one for this video and
    model size. Disabling either transcript path alone still costs no
    transcription, so this asserts the outcome rather than the route taken to
    it: with both disabled and the source check removed, it fails.
    """
    await _job_running_on(world, "twice", "gpt-5.4-nano")
    downloader = CountingDownloader()
    transcriber = CountingTranscriber()
    first = RecordingAnalyzer()

    await run_pipeline("twice", YOUTUBE_URL, deps=_deps(
        tmp_path, transcriber, downloader=downloader, analyzer=first,
    ))
    await _assert_completed(world, "twice")

    # Somebody picks a different model and presses re-run.
    await update_job(world, "twice", analysis_model="gpt-5.4-thorough")
    await world.commit()
    second = RecordingAnalyzer()

    await run_pipeline("twice", YOUTUBE_URL, deps=_deps(
        tmp_path, transcriber, downloader=downloader, analyzer=second,
    ))

    await _assert_completed(world, "twice")
    assert second.models == ["gpt-5.4-thorough"], "the new model was not used"
    assert len(downloader.calls) == 1, "the video was fetched again"
    assert len(transcriber.calls) == 1, "the video was transcribed again"


# ===========================================================================
# The rules stay in one place
# ===========================================================================

# `translator` and `caption_generator` are per-clip actions taken later from
# the job page, deliberately left on the deployment setting: binding them to a
# dropdown seen once at upload time would make their model depend on something
# invisible at the moment they run. `analysis_model` owns the setting's other
# job, as the fallback for a job that recorded nothing.
# `config.py` declares it; the declaration has to live somewhere.
MAY_NAME_THE_SETTING = {
    "config.py",
    "analysis_model.py",
    "translator.py",
    "caption_generator.py",
}


def test_nothing_else_reads_the_configured_model():
    """Four rules travel with the analysis model - which models may be
    offered, which is default, what a job runs on, and what an empty column
    means. Each is one line, which is what makes copying one cheap and
    getting it subtly wrong cheaper.

    This is what stops them re-scattering the first time somebody adds a
    route and copies the nearest-looking line. `test_storage_off_loop` walks
    the same tree for the same reason.
    """
    app_dir = Path(__file__).resolve().parent.parent / "app"
    offenders = []

    for path in sorted(app_dir.rglob("*.py")):
        if path.name in MAY_NAME_THE_SETTING:
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            named = (
                isinstance(node, ast.Attribute) and node.attr == "openai_model"
            ) or (isinstance(node, ast.Name) and node.id == "openai_model")
            if named:
                offenders.append(f"{path.name}:{node.lineno} {ast.unparse(node)}")

    assert offenders == [], (
        "these name the configured model directly; ask `analysis_model` instead"
    )


# ===========================================================================
# Templates remember it
# ===========================================================================


@pytest.mark.asyncio
async def test_a_template_remembers_the_model_and_gives_it_back(
    user_client, two_models,
):
    """A template exists to refill the form. The picker is a form field beside
    the duration boxes, so a template that forgot it would quietly reset
    somebody's choice every time they loaded their own setup."""
    project_id = await _project_via_api(user_client, "Templating")

    made = await user_client.post(f"/api/projects/{project_id}/templates", json={
        "name": "My podcast",
        "min_clip_duration": 20,
        "analysis_model": "model-thorough",
    })
    assert made.status_code == 200, made.text

    listed = await user_client.get(f"/api/projects/{project_id}/templates")
    assert listed.status_code == 200, listed.text
    template = listed.json()["templates"][0]
    assert template["analysis_model"] == "model-thorough"


@pytest.mark.asyncio
async def test_a_template_cannot_hold_a_model_job_creation_would_refuse(
    user_client, two_models,
):
    """Otherwise loading it hands you a form that fails on submit, with the
    refusal pointing at a choice you did not make today."""
    project_id = await _project_via_api(user_client, "BadTemplate")

    res = await user_client.post(f"/api/projects/{project_id}/templates", json={
        "name": "Broken", "analysis_model": "model-invented",
    })

    assert res.status_code == 400
    assert "model-invented" in res.json()["detail"]


@pytest.mark.asyncio
async def test_editing_a_template_cannot_smuggle_in_a_model_either(
    user_client, two_models,
):
    """Create and edit are two doors into the same row, and a rule enforced at
    one of them is not enforced."""
    project_id = await _project_via_api(user_client, "EditTemplate")
    made = await user_client.post(f"/api/projects/{project_id}/templates", json={
        "name": "Fine", "analysis_model": "model-quick",
    })
    template_id = made.json()["id"]

    res = await user_client.patch(f"/api/templates/{template_id}", json={
        "analysis_model": "model-invented",
    })

    assert res.status_code == 400
    assert "model-invented" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_takes_the_model_from_the_form(
    user_client, db, two_models, launches,
):
    """That panel builds a *new* job, and its form carries the picker. Asked
    for rather than inherited, the same as the forced-transcription flag on
    this path: the form shows what the new run will use, so the answer should
    come from the form."""
    await _finished_job(db, "reprompt-a", recorded="model-quick")

    res = await user_client.post("/api/jobs/reprompt-a/retry-with-prompt", json={
        "system_prompt": "Find the best bits.",
        "analysis_model": "model-thorough",
    })

    assert res.status_code == 200, res.text
    new_job = await get_job(db, res.json()["job_id"])
    assert new_job.id != "reprompt-a"
    assert new_job.analysis_model == "model-thorough"


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_and_no_model_keeps_the_old_one(
    user_client, db, two_models, launches,
):
    """Nothing said about the model means the recipe changed in other ways;
    carrying the old one over is what somebody re-running the same video with
    a reworded prompt expects."""
    await _finished_job(db, "reprompt-b", recorded="model-thorough")

    res = await user_client.post("/api/jobs/reprompt-b/retry-with-prompt", json={
        "system_prompt": "Find the best bits.",
    })

    assert res.status_code == 200, res.text
    new_job = await get_job(db, res.json()["job_id"])
    assert new_job.analysis_model == "model-thorough"


def test_the_new_columns_reach_a_database_that_already_exists():
    """`create_all` only builds a column alongside a table it is creating, so
    a column added to a model never reaches a database that already has that
    table - and that is every deployed one. Startup issues the ALTERs.

    Read from the source rather than executed, because the statement is
    PostgreSQL's `ADD COLUMN IF NOT EXISTS` and this suite runs on SQLite,
    which has no such form.
    """
    main_source = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text()

    for table, column in (("jobs", "analysis_model"), ("job_templates", "analysis_model")):
        wanted = f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column}"
        assert wanted in main_source, f"{table}.{column} would never reach a live database"


@pytest.mark.asyncio
async def test_a_job_reports_the_model_that_analysed_it(user_client, db, two_models):
    """Including one that has since been withdrawn: that is still what
    analysed those clips, and the page whose record matters most is the old
    one."""
    await _finished_job(db, "shown-a", recorded="model-thorough")
    await _finished_job(db, "shown-b", recorded="model-withdrawn")

    for job_id, expected in (("shown-a", "model-thorough"), ("shown-b", "model-withdrawn")):
        res = await user_client.get(f"/api/jobs/{job_id}")
        assert res.status_code == 200, res.text
        assert res.json()["analysis_model"] == expected


@pytest.mark.parametrize("junk", [{}, [], 7, {"a": 1}, ["gpt-5.5"]], ids=str)
def test_something_that_is_not_a_model_name_is_refused_not_crashed(junk):
    """The retry routes take an untyped JSON body, so what arrives here need
    not be a string at all. A membership test against a set raises on an
    unhashable operand rather than answering False, which would leave the
    route's `except ValueError` untouched and hand back a 500 with a stack
    trace instead of the 400 it means to send."""
    with pytest.raises(ValueError):
        analysis_model.require_offerable(junk)


@pytest.mark.asyncio
async def test_a_retry_body_carrying_junk_is_refused_politely(
    user_client, db, two_models, launches,
):
    await _finished_job(db, "junk-a", recorded="model-quick")

    res = await user_client.post("/api/jobs/junk-a/retry", json={"analysis_model": {"a": 1}})

    assert res.status_code == 400
    assert launches == []


@pytest.mark.parametrize("mode", ["manual", "merge"])
def test_a_mode_that_runs_no_analysis_has_no_model(mode):
    """The rule is "modes that analyse", not "not manual".

    A clip-merge job stitches finished clips together and never reaches the
    analyze stage, exactly like a manual one. Keying on manual alone gave
    every merge job a recorded model and made its page claim it was analysed.
    """
    assert analysis_model.to_record(mode) is None
    assert analysis_model.to_record(mode, "model-quick") is None
    assert analysis_model.for_job(None, mode=mode) is None
    assert analysis_model.for_job("model-quick", mode=mode) is None


@pytest.mark.parametrize("mode", ["ai", "scene", "story"])
def test_every_mode_that_analyses_has_one(mode, two_models):
    assert analysis_model.to_record(mode) == "model-quick"
    assert analysis_model.to_record(mode, "model-thorough") == "model-thorough"
    assert analysis_model.for_job("model-thorough", mode=mode) == "model-thorough"


@pytest.mark.asyncio
async def test_choosing_a_model_for_a_manual_job_records_nothing(
    user_client, db, two_models,
):
    """The mode decides, not the caller. `POST /api/jobs` takes the field
    whatever the mode, so a manual job could otherwise carry a model it will
    never use - and its page would then claim it was analysed."""
    project_id = await _project_via_api(user_client, "ManualChoice")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=manualmodel",
        "project_id": project_id,
        "mode": "manual",
        "manual_segments": json.dumps([{"start": 0, "end": 5}]),
        "analysis_model": "model-thorough",
    })

    assert res.status_code == 200, res.text
    job = await get_job(db, res.json()["job_id"])
    assert job.analysis_model is None


@pytest.mark.asyncio
async def test_retrying_a_manual_job_with_a_prompt_produces_a_job_that_can_run(
    user_client, db, two_models, launches,
):
    """Supplying a prompt is asking for the video to be analysed.

    This route already drops the manual segments - "don't copy manual segments
    for prompt editing" - so the new job has a manual mode and nothing manual
    about it, and the pipeline's dispatch falls through to the AI path. That
    left a job whose mode says it records no model being handed to the stage
    that requires one, which failed only after the download and the
    transcription had been paid for.
    """
    db.add(Project(id="manual-proj", user_id="user-1", name="Manual"))
    await db.flush()
    db.add(JobRecord(
        id="manual-a", user_id="user-1", project_id="manual-proj",
        source_type="youtube", source_url="https://youtube.com/watch?v=x",
        status="complete", platforms="instagram", mode="manual", title="Hand-cut",
        manual_segments=json.dumps([{"start": 0, "end": 5}]),
    ))
    await db.commit()

    res = await user_client.post("/api/jobs/manual-a/retry-with-prompt", json={
        "system_prompt": "Find the best bits.",
        "analysis_model": "model-thorough",
    })

    assert res.status_code == 200, res.text
    new_job = await get_job(db, res.json()["job_id"])
    assert new_job.mode in analysis_model.ANALYSING_MODES, (
        "a job asked to analyse must be in a mode that analyses"
    )
    assert new_job.analysis_model == "model-thorough"


@pytest.mark.parametrize("mode", ["manual", "merge"])
@pytest.mark.asyncio
async def test_re_running_a_job_that_analyses_nothing_records_no_model(
    user_client, db, two_models, launches, mode,
):
    """Plain retry is a write path like any other, so the mode decides here
    too. Writing the chosen model straight to the column would file one
    against a job that never runs the analyzer, and its page would then say
    it had been analysed - and if that model were later withdrawn, the job
    would refuse to retry at all."""
    db.add(Project(id=f"norun-{mode}-proj", user_id="user-1", name="No analysis"))
    await db.flush()
    db.add(JobRecord(
        id=f"norun-{mode}", user_id="user-1", project_id=f"norun-{mode}-proj",
        source_type="youtube", source_url="https://youtube.com/watch?v=x",
        status="complete", platforms="instagram", mode=mode, title="No analysis",
    ))
    await db.commit()

    res = await user_client.post(
        f"/api/jobs/norun-{mode}/retry", json={"analysis_model": "model-thorough"}
    )

    assert res.status_code == 200, res.text
    job = await get_job(db, f"norun-{mode}")
    assert job.analysis_model is None
