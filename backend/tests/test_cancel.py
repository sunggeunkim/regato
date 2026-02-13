import pytest

from app.db_models import JobRecord


@pytest.mark.asyncio
async def test_cancel_running_job(user_client, db):
    job = JobRecord(
        id="cancel-running",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="transcribing",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/cancel-running/cancel")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "cancelled"

    # Verify job status updated
    res = await user_client.get("/api/jobs/cancel-running")
    assert res.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cancel_queued_job(user_client, db):
    job = JobRecord(
        id="cancel-queued",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="queued",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/cancel-queued/cancel")
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cannot_cancel_completed_job(user_client, db):
    job = JobRecord(
        id="cancel-complete",
        user_id="user-1",
        source_type="youtube",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/cancel-complete/cancel")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_cannot_cancel_failed_job(user_client, db):
    job = JobRecord(
        id="cancel-failed",
        user_id="user-1",
        source_type="youtube",
        status="failed",
        error="Something broke",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/cancel-failed/cancel")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_cannot_cancel_other_users_job(user_client, db):
    job = JobRecord(
        id="cancel-other",
        user_id="other-user",
        source_type="youtube",
        status="transcribing",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/cancel-other/cancel")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_cancel_nonexistent_job(user_client):
    res = await user_client.post("/api/jobs/nonexistent/cancel")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_retry_cancelled_job(user_client, db):
    job = JobRecord(
        id="retry-cancelled",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="cancelled",
        error="Cancelled by user",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/retry-cancelled/retry")
    assert res.status_code == 200
    assert res.json()["status"] == "queued"


@pytest.mark.asyncio
async def test_delete_cancelled_job(user_client, db):
    job = JobRecord(
        id="del-cancelled",
        user_id="user-1",
        source_type="youtube",
        status="cancelled",
    )
    db.add(job)
    await db.commit()

    res = await user_client.delete("/api/jobs/del-cancelled")
    assert res.status_code == 200

    res = await user_client.get("/api/jobs/del-cancelled")
    assert res.status_code == 404
