"""A job cancelled while queued for the GPU must not transcribe.

Companion to tests/test_worker.py, which pins the GPU lock's own contract.
This one proves the pipeline hands its cancellation check down to the
transcription runner. Without that wiring the guarantee never reaches
production, however correct the lock is.
"""

import dataclasses

import pytest

from app.job_repository import create_job, get_job
from app.services.pipeline import request_cancel, run_pipeline
from tests.test_pipeline_integration import _build_fake_deps, pipeline_user  # noqa: F401


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_job_cancelled_while_waiting_for_gpu_never_transcribes(
    db, pipeline_user, tmp_path
):
    """Cancellation arriving during the GPU wait is caught before any work.

    The between-stage check cannot help here: it already passed when the
    transcribe stage began. Only the check inside the GPU slot can catch it.
    """
    from tests.conftest import TestSessionLocal

    job_id = "cancel-during-gpu-wait"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    async def cancel_arrives_while_queued(
        func, *args, check_cancelled=None, on_queued=None, on_started=None
    ):
        """Stands in for the GPU lock: the user cancels while we wait our turn."""
        request_cancel(job_id)
        if check_cancelled is not None:
            check_cancelled()
        return func(*args)

    deps = dataclasses.replace(
        deps, run_transcription_in_thread=cancel_arrives_while_queued
    )

    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    assert fakes["transcriber"].calls == []
    loaded = await get_job(db, job_id)
    assert loaded.status == "cancelled"
