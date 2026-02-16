import pytest

from app.db_models import JobRecord, ClipRecord, ClipExportRecord


@pytest.mark.asyncio
async def test_retry_failed_job(user_client, db):
    job = JobRecord(
        id="retry-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Something went wrong",
        progress_percent=40,
        progress_message="Analyzing...",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/retry-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["job_id"] == "retry-job"
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_retry_clears_old_clips(user_client, db):
    job = JobRecord(
        id="retry-clips-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Failed during export",
    )
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id="old-clip",
        job_id="retry-clips-job",
        index=0,
        title="Old Clip",
        start_time=0,
        end_time=30,
        duration=30,
        virality_score=8,
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        id="old-export",
        clip_id="old-clip",
        platform="instagram",
        filename="clip_001_instagram.mp4",
        file_size_bytes=1024,
        download_url="/api/clips/retry-clips-job/clip_001_instagram.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.post("/api/jobs/retry-clips-job/retry")
    assert res.status_code == 200

    # Verify job was reset
    res = await user_client.get("/api/jobs/retry-clips-job")
    data = res.json()
    assert data["status"] == "queued"
    assert data["error"] is None
    assert data["progress_percent"] == 0
    assert len(data["clips"]) == 0


@pytest.mark.asyncio
async def test_can_retry_stuck_job_in_intermediate_state(user_client, db):
    # Jobs in intermediate states can be retried (useful if server restarts)
    job = JobRecord(
        id="stuck-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="transcribing",
        progress_percent=25,
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/stuck-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_can_retry_complete_job(user_client, db):
    # Completed jobs can be retried (useful for re-running with different settings)
    job = JobRecord(
        id="complete-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/complete-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_cannot_retry_queued_job(user_client, db):
    job = JobRecord(
        id="queued-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="queued",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/queued-job/retry")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_cannot_retry_other_users_job(user_client, db):
    job = JobRecord(
        id="other-user-job",
        user_id="other-user-id",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Error",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/other-user-job/retry")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_retry_nonexistent_job(user_client):
    res = await user_client.post("/api/jobs/nonexistent/retry")
    assert res.status_code == 404
