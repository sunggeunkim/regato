"""How long each stage of a job took.

Total wall clock is the only signal today, so every question about where time
goes rests on inference - and the inference has already been shown wrong, by
extrapolating a benchmark clip to a figure larger than the whole job took.
Recording each stage makes those questions answerable.
"""

import json

import pytest

from app.db_models import JobRecord
from app.services.pipeline_runner import JobCancelledError, run_stages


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
