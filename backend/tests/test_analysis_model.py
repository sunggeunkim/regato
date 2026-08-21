"""The analysis model: which OpenAI model reads a transcript and picks the clips.

The module answers two questions and only one of them can refuse. Asking what a
job runs on is a question of fact - a manual job runs no analysis, a retired
model is still what analysed the job that recorded it. Asking whether a model
may be *chosen* is the question that says no, and only routes ask it.

See `docs/adr/0009-the-analysis-model-is-chosen-per-job.md`.
"""

import pytest

from app import analysis_model
from app.config import settings
from app.job_repository import create_job
from app.models import ClipSuggestion, StorySegment, StorySuggestion
from app.services.pipeline import run_pipeline
from tests.test_transcript_reuse import (  # noqa: F401 - `world` is a fixture
    YOUTUBE_KEY,
    YOUTUBE_URL,
    _assert_completed,
    _deps,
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
