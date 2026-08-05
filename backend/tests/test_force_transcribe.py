"""Forcing a fresh transcription when the stored one turned out to be wrong.

A stored transcript can be wrong for reasons the cache cannot detect - a
truncated download yt-dlp called a success, the wrong audio track, a video whose
audio was replaced upstream. Once such an entry exists every later job about
that video inherits it, so a user needs a way to say "transcribe this again and
replace what is stored".

These drive the real pipeline against the same fakes the reuse tests use, so
"this run transcribed" and "this run did not" are facts about the run rather
than an absence of evidence. No real Whisper model is ever constructed.

The tests that only run the pipeline are marked ``real_pipeline``, since that
is exactly what they are for. The ones that create a job through the API are
not: the launch the route does must stay stubbed, or a request would start a
second run behind the test while it drives its own.
"""

import json

import pytest

from app.db_models import JobRecord, Project
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.models import Transcript, TranscriptSegment, Word
from tests.test_transcript_reuse import (  # noqa: F401 - `world` is a fixture
    UPLOAD_KEY,
    YOUTUBE_KEY,
    YOUTUBE_URL,
    CountingTranscriber,
    _assert_completed,
    _deps,
    _entries,
    _project_via_api,
    _seed_stored_transcript,
    _transcribe_messages,
    _upload_source,
    world,
)
from app.services.pipeline import run_pipeline


async def _job(db, job_id, *, source_key, force_transcribe=False, project_id="p_t1",
               user_id="alice", source_type="youtube"):
    """A job about one video, optionally one that transcribes from scratch.

    The reuse tests have the same helper without the flag; it is repeated here
    rather than widened there so that a test about forcing says on its own face
    which of its jobs forces and which does not.
    """
    await create_job(
        db,
        job_id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type=source_type,
        source_url=YOUTUBE_URL if source_type == "youtube" else None,
        source_key=source_key,
        platforms="instagram",
        force_transcribe=force_transcribe,
    )
    await db.commit()


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_forced_job_transcribes_though_a_transcript_is_stored(world, tmp_path):
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY, force_transcribe=True)

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    forced = CountingTranscriber()
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, forced))

    assert len(forced.calls) == 1, "the stored transcript should have been ignored"
    await _assert_completed(world, "job-b")


class FullerTranscriber(CountingTranscriber):
    """Stands in for a second pass that heard what the first one missed."""

    def transcribe(self, video_path, job_dir):
        first_pass = super().transcribe(video_path, job_dir)
        missed = TranscriptSegment(
            start=2.0, end=4.0, text="The line the first pass missed",
            words=[Word(start=2.0, end=4.0, text="missed")],
        )
        return Transcript(
            duration=4.0, language="en", segments=[*first_pass.segments, missed],
        )


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_forced_transcript_replaces_the_stored_one(world, tmp_path):
    """One entry per video, model and audience - forcing corrects the entry
    that is there rather than leaving a second one beside it for later jobs to
    choose between."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY, force_transcribe=True)

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, FullerTranscriber()))

    entry, = await _entries(world)
    assert entry.segment_count == 2, "the row still describes the transcript it replaced"
    assert entry.duration == 4.0
    stored = json.loads((tmp_path / entry.storage_key).read_text())
    assert stored["segments"][1]["text"] == "The line the first pass missed"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_re_running_a_forced_job_transcribes_again(world, tmp_path):
    """The flag stays on the job, so running the job again forces again.

    This job's own transcript is the first thing a run would otherwise trust,
    and trusting nothing that is already there is the whole point of asking.
    """
    await _job(world, "job-a", source_key=YOUTUBE_KEY, force_transcribe=True)
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))

    again = CountingTranscriber()
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path, again))

    assert len(again.calls) == 1, "the job's own transcript should have been ignored"
    await _assert_completed(world, "job-a")


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_forcing_an_upload_corrects_only_its_own_tenants_entry(world, tmp_path):
    """An upload is filed per tenant, so a forced run rewrites its own tenant's
    entry and cannot touch the one another tenant holds for the same bytes."""
    for job_id, project_id, user_id in (
        ("job-a", "p_t1", "alice"), ("job-b", "p_t2", "bob"),
    ):
        await _job(world, job_id, source_key=UPLOAD_KEY, project_id=project_id,
                   user_id=user_id, source_type="upload")
    await _job(world, "job-c", source_key=UPLOAD_KEY, project_id="p_t1",
               user_id="alice", source_type="upload", force_transcribe=True)

    for job_id in ("job-a", "job-b"):
        await run_pipeline(job_id, _upload_source(tmp_path, job_id), deps=_deps(tmp_path))
    await run_pipeline(
        "job-c", _upload_source(tmp_path, "job-c"),
        deps=_deps(tmp_path, FullerTranscriber()),
    )

    by_scope = {entry.scope: entry for entry in await _entries(world)}
    assert sorted(by_scope) == ["tenant:t1", "tenant:t2"]
    assert by_scope["tenant:t1"].segment_count == 2, "the forced run's own entry"
    assert by_scope["tenant:t2"].segment_count == 1, "another tenant's entry is untouched"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_progress_says_the_transcription_was_forced(world, tmp_path):
    """Somebody watching the job page has to be able to tell that this run
    really did re-transcribe, since the whole reason they asked was that they
    did not trust what a previous run produced."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY, force_transcribe=True)
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))

    queue = event_bus.subscribe("job-b")
    try:
        await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path))
        messages = _transcribe_messages(queue)
    finally:
        event_bus.unsubscribe("job-b", queue)

    assert messages[0] == (
        "Transcribing from scratch at your request "
        "(ignoring any transcript already stored)..."
    )
    assert messages[-1] == (
        "Transcription complete - transcribed from scratch at your request (1 segments)"
    )


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_replacing_a_shared_entry_records_who_did_it(world, tmp_path, caplog):
    """A YouTube transcript is filed `global`, so a forced run rewrites the one
    entry every tenant reuses. That is the deal the store is built on - an entry
    is raw Whisper output and anyone can produce another - but it means a bad
    forced run degrades a shared thing, so the overwrite leaves a trace naming
    who asked for it."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY, project_id="p_t2",
               user_id="bob", force_transcribe=True)

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    with caplog.at_level("INFO"):
        await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path))

    replaced = [r.getMessage() for r in caplog.records if "replaced" in r.getMessage()]
    assert replaced, "replacing a shared entry should say so"
    assert "bob" in replaced[0]
    assert "global" in replaced[0]
    assert YOUTUBE_KEY in replaced[0]


# ---- asking for it ----

@pytest.mark.asyncio
async def test_a_new_job_can_be_asked_to_transcribe_from_scratch(user_client, db):
    project_id = await _project_via_api(user_client, "Force")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=forcedvideo",
        "project_id": project_id,
        "force_transcribe": "true",
    })
    assert res.status_code == 200, res.text

    job = await get_job(db, res.json()["job_id"])
    assert job.force_transcribe is True


@pytest.mark.asyncio
async def test_a_new_job_reuses_what_is_stored_unless_asked_not_to(user_client, db):
    project_id = await _project_via_api(user_client, "Default")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=normalvideo",
        "project_id": project_id,
    })
    assert res.status_code == 200, res.text

    job = await get_job(db, res.json()["job_id"])
    assert job.force_transcribe is False


@pytest.mark.asyncio
async def test_a_job_reports_that_it_forces_transcription(user_client, db):
    """The flag outlives the run that was asked for it, and plain retry re-runs
    the same job. Somebody about to hit retry has to be able to see that this
    job transcribes again rather than reusing the transcript in front of them."""
    db.add(Project(id="p-shown", user_id="user-1", name="Shown"))
    await db.flush()
    db.add_all([
        JobRecord(id="forced", user_id="user-1", project_id="p-shown", status="complete",
                  source_type="youtube", title="Forced", force_transcribe=True),
        JobRecord(id="ordinary", user_id="user-1", project_id="p-shown", status="complete",
                  source_type="youtube", title="Ordinary"),
    ])
    await db.commit()

    forced = await user_client.get("/api/jobs/forced")
    ordinary = await user_client.get("/api/jobs/ordinary")

    assert forced.status_code == 200, forced.text
    assert forced.json()["force_transcribe"] is True
    assert ordinary.json()["force_transcribe"] is False


@pytest.mark.asyncio
async def test_a_retry_refuses_a_force_transcribe_that_is_not_a_boolean(user_client, db):
    """A JSON body is untyped, and the string "false" is truthy in Python. Read
    loosely it would mean the opposite of what the caller asked for, and the
    cost of getting it backwards is a whole transcription."""
    db.add(Project(id="p-typed", user_id="user-1", name="Typed"))
    await db.flush()
    db.add(JobRecord(
        id="typed", user_id="user-1", project_id="p-typed", status="complete",
        source_type="youtube", title="Original",
        source_url="https://www.youtube.com/watch?v=typedvideoo",
    ))
    await db.commit()

    res = await user_client.post("/api/jobs/typed/retry-with-prompt", json={
        "system_prompt": "Find the best bits",
        "force_transcribe": "false",
    })

    assert res.status_code == 400, res.text
    assert "force_transcribe" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_can_force_a_fresh_transcription(
    user_client, db, tmp_path
):
    """The other moment a user acts on a bad transcript: they are looking at
    the job that produced it."""
    from app.config import settings

    source = "https://www.youtube.com/watch?v=forceretryy"
    await _seed_stored_transcript(tmp_path, "youtube:forceretryy")
    db.add(Project(id="p-force", user_id="user-1", name="Force"))
    await db.flush()
    db.add(JobRecord(
        id="original", user_id="user-1", project_id="p-force", status="complete",
        source_type="youtube", title="Original", source_url=source,
        source_key="youtube:forceretryy",
    ))
    await db.commit()
    (settings.data_dir / "jobs" / "original" / "clips").mkdir(parents=True, exist_ok=True)

    res = await user_client.post("/api/jobs/original/retry-with-prompt", json={
        "system_prompt": "Find the best bits",
        "force_transcribe": True,
    })
    assert res.status_code == 200, res.text
    new_job_id = res.json()["job_id"]
    assert (await get_job(db, new_job_id)).force_transcribe is True

    transcriber = CountingTranscriber()
    await run_pipeline(new_job_id, source, deps=_deps(tmp_path, transcriber))

    assert len(transcriber.calls) == 1, "the stored transcript should have been ignored"
    await _assert_completed(db, new_job_id)
