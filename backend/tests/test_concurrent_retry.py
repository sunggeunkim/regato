"""Two pipelines must never run against one job.

Retry accepts a job in a live status on purpose: a job stranded by a restart
sits in that status forever with nothing behind it, and retry is the only way
to rescue it. But a job that really is running has a task that will keep
writing, so retrying it puts two pipelines on the same job, the same
transcript and the same clips, interleaved arbitrarily.

The two cases look identical in the database. Telling them apart is the whole
problem.
"""

import asyncio

import pytest

from app.db_models import JobRecord, Project
from app.services import pipeline


@pytest.fixture(autouse=True)
def _no_real_pipeline(monkeypatch):
    """Retry launches the pipeline as a background task. These tests are about
    who is allowed to launch it, not what it does, so record the launches
    instead of downloading and transcribing anything."""
    launched: list[str] = []

    async def fake_run_pipeline(job_id, source, **kwargs):
        launched.append(job_id)
        with pipeline.running_pipeline(job_id):
            await asyncio.sleep(0)

    monkeypatch.setattr(pipeline, "run_pipeline", fake_run_pipeline)
    yield launched
    pipeline._live_pipelines.clear()
    pipeline._cancelled_jobs.clear()


async def _job(db, *, job_id, status):
    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Retry guard"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="youtube", source_url="https://youtube.com/watch?v=x",
        status=status, platforms="instagram", mode="ai", title="A job",
    ))
    await db.flush()
    await db.commit()


@pytest.mark.asyncio
async def test_retrying_a_job_with_a_live_pipeline_is_refused(user_client, db):
    await _job(db, job_id="cr-live", status="transcribing")

    with pipeline.running_pipeline("cr-live"):
        res = await user_client.post("/api/jobs/cr-live/retry")

    assert res.status_code == 409
    assert "still running" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_retrying_a_cancelled_job_that_has_not_stopped_yet_says_so(
    user_client, db,
):
    """Cancelling marks the row straight away, but the run only notices between
    stages - minutes, during a transcription. Retry must still refuse, but it
    must not tell the user to cancel a job they have already cancelled."""
    await _job(db, job_id="cr-stopping", status="transcribing")

    with pipeline.running_pipeline("cr-stopping"):
        cancel = await user_client.post("/api/jobs/cr-stopping/cancel")
        assert cancel.status_code == 200

        res = await user_client.post("/api/jobs/cr-stopping/retry")

    detail = res.json()["detail"].lower()
    assert res.status_code == 409
    assert "still stopping" in detail
    assert "cancel it" not in detail


@pytest.mark.asyncio
async def test_retrying_a_job_stranded_by_a_restart_is_allowed(user_client, db):
    """Nothing is running, so the live status is a leftover. This is the case
    retry exists for and must keep working."""
    await _job(db, job_id="cr-stranded", status="transcribing")

    res = await user_client.post("/api/jobs/cr-stranded/retry")

    assert res.status_code == 200


@pytest.mark.asyncio
async def test_two_retries_arriving_together_start_only_one_pipeline(
    user_client, db, _no_real_pipeline,
):
    """The window the guard has to cover. Both requests read the same stored
    status and neither can see the other's uncommitted write, so the only thing
    that can tell them apart is the claim - which has to be taken before the
    handler's first await, or both get through and two pipelines end up writing
    the same job."""
    await _job(db, job_id="cr-race", status="failed")

    first, second = await asyncio.gather(
        user_client.post("/api/jobs/cr-race/retry"),
        user_client.post("/api/jobs/cr-race/retry"),
    )

    codes = sorted([first.status_code, second.status_code])
    assert codes == [200, 409], f"expected exactly one retry to be accepted, got {codes}"

    refused = first if first.status_code == 409 else second
    assert "still running" in refused.json()["detail"].lower()

    await asyncio.sleep(0)
    assert _no_real_pipeline == ["cr-race"], "exactly one pipeline must be launched"


@pytest.mark.asyncio
async def test_a_retry_that_fails_before_launching_releases_its_claim(
    user_client, db, _no_real_pipeline,
):
    """A claim taken by a handler that then blows up must not survive it, or a
    single failed retry would leave the job unretryable forever."""
    from app.routes import jobs as jobs_route

    await _job(db, job_id="cr-boom", status="failed")

    async def exploding_clear_clips(*args, **kwargs):
        raise RuntimeError("boom")

    # Its own context, so undoing this patch leaves the pipeline stub in place.
    # Reverting that too would send the retry below at a real yt-dlp download.
    with pytest.MonkeyPatch.context() as failing:
        failing.setattr(jobs_route, "clear_clips", exploding_clear_clips)
        with pytest.raises(RuntimeError):
            await user_client.post("/api/jobs/cr-boom/retry")

    assert not pipeline.is_pipeline_running("cr-boom")

    res = await user_client.post("/api/jobs/cr-boom/retry")
    assert res.status_code == 200
    await asyncio.sleep(0)
    assert _no_real_pipeline == ["cr-boom"]


@pytest.mark.asyncio
async def test_retrying_a_finished_job_is_unaffected(user_client, db):
    await _job(db, job_id="cr-done", status="complete")

    res = await user_client.post("/api/jobs/cr-done/retry")

    assert res.status_code == 200


@pytest.mark.asyncio
async def test_retry_with_prompt_already_refuses_a_running_job(user_client, db):
    """It only ever accepted terminal statuses, so it was never open to this in
    the way plain retry was. Pinning that, because the two endpoints look alike
    and the protection is easy to remove by accident."""
    await _job(db, job_id="cr-live-2", status="analyzing")

    res = await user_client.post(
        "/api/jobs/cr-live-2/retry-with-prompt",
        json={"system_prompt": "Find the best bits"},
    )

    assert res.status_code == 400
    assert "completed, failed, or cancelled" in res.json()["detail"]


@pytest.mark.asyncio
async def test_a_pipeline_stops_being_live_once_it_finishes(user_client, db):
    await _job(db, job_id="cr-finished", status="transcribing")

    with pipeline.running_pipeline("cr-finished"):
        pass

    res = await user_client.post("/api/jobs/cr-finished/retry")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_a_pipeline_stops_being_live_even_when_it_raises(user_client, db):
    """A crashed run must not leave the job unretryable forever - that would
    turn a transient failure into a permanently stuck job."""
    await _job(db, job_id="cr-crashed", status="transcribing")

    with pytest.raises(RuntimeError):
        with pipeline.running_pipeline("cr-crashed"):
            raise RuntimeError("boom")

    res = await user_client.post("/api/jobs/cr-crashed/retry")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_startup_marks_jobs_stranded_by_a_restart_as_failed(db):
    """Nothing can be running when the process has only just booted, so a job
    left in a live status is a leftover. Saying so beats leaving it looking
    busy forever."""
    from app.main import fail_stranded_jobs

    await _job(db, job_id="cr-boot-live", status="transcribing")
    await _job(db, job_id="cr-boot-done", status="complete")
    live = await db.get(JobRecord, "cr-boot-live")
    live.progress_percent = 40
    live.progress_message = "Transcribing..."
    await db.commit()

    await fail_stranded_jobs(db)
    await db.commit()

    stranded = await db.get(JobRecord, "cr-boot-live")
    finished = await db.get(JobRecord, "cr-boot-done")
    await db.refresh(stranded)
    await db.refresh(finished)

    assert stranded.status == "failed"
    assert "restart" in (stranded.error or "").lower()
    assert finished.status == "complete", "a finished job must not be touched"

    # Finished like any other terminal transition, so the job does not show no
    # elapsed time beside a progress message reading "Transcribing...".
    assert stranded.finished_at is not None
    assert stranded.progress_percent == 0
    assert stranded.progress_message == ""
