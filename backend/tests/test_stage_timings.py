"""How long each stage of a job took.

Total wall clock is the only signal today, so every question about where time
goes rests on inference - and the inference has already been shown wrong, by
extrapolating a benchmark clip to a figure larger than the whole job took.
Recording each stage makes those questions answerable.
"""

import json

import pytest

from app.db_models import JobRecord
from app.job_repository import create_job, get_job
from app.services.pipeline import run_pipeline
from app.services.pipeline_runner import JobCancelledError, run_stages
from tests.test_pipeline_integration import (  # noqa: F401 - fixture import
    _build_fake_deps,
    pipeline_user,
)


def _record(into):
    async def record(name, seconds):
        into[name] = seconds
    return record


class _Stage:
    def __init__(self, name, fail=False):
        self.name = name
        self.fail = fail

    async def run(self, ctx) -> None:
        if self.fail:
            raise RuntimeError(f"{self.name} blew up")


@pytest.mark.asyncio
async def test_every_stage_that_runs_is_timed():
    recorded: dict[str, float] = {}

    await run_stages(
        [_Stage("download"), _Stage("transcribe"), _Stage("analyze")],
        ctx=None,
        on_stage_finished=_record(recorded),
    )

    assert list(recorded) == ["download", "transcribe", "analyze"]
    assert all(v >= 0 for v in recorded.values())


@pytest.mark.asyncio
async def test_a_failing_stage_keeps_the_timings_of_the_ones_before_it():
    """A job that fails is exactly when the timings are most worth having -
    they say how far it got and what it spent the time on."""
    recorded: dict[str, float] = {}

    with pytest.raises(RuntimeError):
        await run_stages(
            [_Stage("download"), _Stage("transcribe", fail=True), _Stage("analyze")],
            ctx=None,
            on_stage_finished=_record(recorded),
        )

    assert "download" in recorded
    assert "transcribe" in recorded, "the stage that failed was not timed"
    assert "analyze" not in recorded


@pytest.mark.asyncio
async def test_a_cancelled_job_keeps_what_it_had():
    recorded: dict[str, float] = {}
    calls = {"n": 0}

    def check_cancelled() -> None:
        calls["n"] += 1
        if calls["n"] > 2:
            raise JobCancelledError("cancelled")

    with pytest.raises(JobCancelledError):
        await run_stages(
            [_Stage("download"), _Stage("transcribe"), _Stage("analyze")],
            ctx=None,
            check_cancelled=check_cancelled,
            on_stage_finished=_record(recorded),
        )

    assert list(recorded) == ["download", "transcribe"]


@pytest.mark.asyncio
async def test_a_failed_save_does_not_change_what_the_job_reports():
    """Recording a timing writes to the database, and it does that in a
    ``finally``. If that write fails - a dropped connection, a restart, the very
    thing per-stage saving exists to survive - the job must still come out
    cancelled rather than failed. Timings must never rewrite the outcome of the
    thing they measure."""
    async def record_that_fails(name, seconds):
        raise RuntimeError("the database went away")

    class _CancelledStage:
        name = "download"

        async def run(self, ctx) -> None:
            raise JobCancelledError("cancelled")

    with pytest.raises(JobCancelledError):
        await run_stages(
            [_CancelledStage()],
            ctx=None,
            on_stage_finished=record_that_fails,
        )

    with pytest.raises(RuntimeError, match="transcribe blew up"):
        await run_stages(
            [_Stage("transcribe", fail=True)],
            ctx=None,
            on_stage_finished=record_that_fails,
        )


@pytest.mark.asyncio
async def test_timings_are_returned_for_a_job(user_client, db):
    """They have to survive a restart to be worth anything, so they are read
    back from storage rather than from memory."""
    db.add(JobRecord(
        id="st-job-1", user_id="user-1", source_type="upload", status="complete",
        platforms="instagram",
        stage_timings=json.dumps({"download": 12.5, "transcribe": 240.0}),
    ))
    await db.commit()

    res = await user_client.get("/api/jobs/st-job-1")
    assert res.status_code == 200
    assert res.json()["stage_timings"] == {"download": 12.5, "transcribe": 240.0}


@pytest.mark.asyncio
async def test_a_job_with_no_timings_reports_none_rather_than_failing(
    user_client, db
):
    """Jobs that ran before this existed must still load."""
    db.add(JobRecord(
        id="st-job-2", user_id="user-1", source_type="upload", status="complete",
        platforms="instagram",
    ))
    await db.commit()

    res = await user_client.get("/api/jobs/st-job-2")
    assert res.status_code == 200
    assert res.json()["stage_timings"] == {}


@pytest.mark.asyncio
async def test_a_real_run_saves_a_timing_for_every_stage(db, pipeline_user, tmp_path):
    """The whole point is answering "where did this job spend its time", so run
    the assembled pipeline and read the answer back off the job record."""
    from tests.conftest import TestSessionLocal

    await create_job(
        db, job_id="timed-job", user_id=pipeline_user.id, source_type="youtube",
        source_url="https://example.com/v", platforms="instagram",
    )
    await db.commit()
    deps, _ = _build_fake_deps(tmp_path, TestSessionLocal)

    await run_pipeline("timed-job", "https://example.com/v", deps=deps)

    loaded = await get_job(db, "timed-job")
    assert loaded.status == "complete"
    timings = json.loads(loaded.stage_timings)
    assert list(timings) == [
        "download", "transcribe", "analyze", "prepare_captions", "process_clips",
    ]
    assert all(isinstance(v, float) and v >= 0 for v in timings.values())


@pytest.mark.asyncio
async def test_a_job_that_fails_still_says_where_the_time_went(
    db, pipeline_user, tmp_path
):
    """Saving as each stage ends, rather than once at the end, is what makes
    the timings survive a job that never reaches the end."""
    from tests.conftest import TestSessionLocal

    await create_job(
        db, job_id="broken-job", user_id=pipeline_user.id, source_type="youtube",
        source_url="https://example.com/v", platforms="instagram",
    )
    await db.commit()
    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    def explode(*args, **kwargs):
        raise RuntimeError("OpenAI is down")
    fakes["analyzer"].analyze_transcript = explode

    await run_pipeline("broken-job", "https://example.com/v", deps=deps)

    loaded = await get_job(db, "broken-job")
    assert loaded.status == "failed"
    timings = json.loads(loaded.stage_timings)
    assert list(timings) == ["download", "transcribe", "analyze"]


@pytest.mark.asyncio
async def test_time_waiting_for_the_gpu_is_recorded_apart_from_transcribing(
    db, tmp_path
):
    """Otherwise the transcribe figure reads as work when most of it may have
    been a queue - which is exactly the inference these timings replace."""
    import asyncio
    from types import SimpleNamespace

    from app.event_bus import event_bus
    from app.services.pipeline import PipelineDeps, TranscribeStage, PipelineContext
    from app.services.storage import get_storage_backend
    from app.models import Transcript, TranscriptSegment
    from tests.conftest import TestSessionLocal

    db.add(JobRecord(
        id="st-gpu", user_id="user-1", source_type="upload", status="queued",
        platforms="instagram", mode="ai",
    ))
    await db.commit()

    async def fake_transcription(func, *args, check_cancelled=None,
                                 on_queued=None, on_started=None):
        # The worker reports queued, waits, then reports started.
        if on_queued:
            await on_queued()
        await asyncio.sleep(0.05)
        if on_started:
            await on_started()
        return Transcript(
            segments=[TranscriptSegment(start=0.0, end=1.0, text="hi", words=[])],
            language="en", duration=1.0,
        )

    deps = PipelineDeps(
        downloader=SimpleNamespace(), transcriber=SimpleNamespace(transcribe=None),
        analyzer=SimpleNamespace(), extractor=SimpleNamespace(),
        cropper=SimpleNamespace(), captioner=SimpleNamespace(),
        audio_mixer=SimpleNamespace(), overlay=SimpleNamespace(),
        exporter=SimpleNamespace(), merger=SimpleNamespace(),
        run_in_thread=None, run_transcription_in_thread=fake_transcription,
        storage_backend_factory=get_storage_backend,
        session_maker=TestSessionLocal, publish=event_bus.publish, data_dir=tmp_path,
    )
    ctx = PipelineContext.for_job("st-gpu", "src.mp4", deps)
    ctx.video_path.parent.mkdir(parents=True, exist_ok=True)
    ctx.video_path.write_bytes(b"video")

    await TranscribeStage().run(ctx)

    assert "waiting_for_gpu" in ctx.stage_timings, (
        "the queue wait was folded into the transcribe figure"
    )
    assert ctx.stage_timings["waiting_for_gpu"] >= 0.05
