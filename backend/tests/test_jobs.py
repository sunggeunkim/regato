import pytest

from app.db_models import JobRecord


@pytest.mark.asyncio
async def test_list_jobs_empty(user_client):
    res = await user_client.get("/api/jobs")
    assert res.status_code == 200
    data = res.json()
    assert data["jobs"] == []
    assert data["total"] == 0


@pytest.mark.asyncio
async def test_list_jobs_scoped_to_user(user_client, admin_client, db):
    # Insert a job for the approved user
    job = JobRecord(
        id="job-user-1",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
    )
    db.add(job)
    await db.commit()

    # User can see their own job
    res = await user_client.get("/api/jobs")
    assert res.status_code == 200
    assert len(res.json()["jobs"]) == 1

    # Admin sees no jobs (they have none)
    res = await admin_client.get("/api/jobs")
    assert res.status_code == 200
    assert len(res.json()["jobs"]) == 0


@pytest.mark.asyncio
async def test_get_job_detail(user_client, db):
    job = JobRecord(
        id="job-detail-1",
        user_id="user-1",
        source_type="upload",
        source_filename="video.mp4",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/job-detail-1")
    assert res.status_code == 200
    data = res.json()
    assert data["id"] == "job-detail-1"
    assert data["source_filename"] == "video.mp4"


@pytest.mark.asyncio
async def test_get_job_not_owned(admin_client, db):
    # Job belongs to user-1, admin tries to access
    job = JobRecord(
        id="job-not-mine",
        user_id="user-1",
        source_type="youtube",
        status="queued",
    )
    db.add(job)
    await db.commit()

    # Admin CAN access any job
    res = await admin_client.get("/api/jobs/job-not-mine")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_get_job_not_found(user_client):
    res = await user_client.get("/api/jobs/nonexistent")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_jobs_require_auth(anon_client):
    res = await anon_client.get("/api/jobs")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_pending_user_cannot_access_jobs(pending_client):
    res = await pending_client.get("/api/jobs")
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_list_jobs_filter_by_status(user_client, db):
    for i, status in enumerate(["complete", "failed", "complete"]):
        job = JobRecord(
            id=f"filter-job-{i}",
            user_id="user-1",
            source_type="youtube",
            status=status,
        )
        db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs?status=complete")
    assert res.status_code == 200
    jobs = res.json()["jobs"]
    assert len(jobs) == 2
    assert all(j["status"] == "complete" for j in jobs)
