import pytest

from app.db_models import JobRecord, Project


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


@pytest.mark.asyncio
async def test_create_job_requires_project(user_client):
    res = await user_client.post(
        "/api/jobs",
        data={"youtube_url": "https://youtube.com/watch?v=test"},
    )
    assert res.status_code == 400
    assert "project_id" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_job_invalid_project(user_client):
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "nonexistent",
        },
    )
    assert res.status_code == 400
    assert "not found" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_job_with_project(user_client, db):
    project = Project(id="test-proj", user_id="user-1", name="Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "test-proj",
        },
    )
    assert res.status_code == 200
    assert res.json()["status"] == "queued"


@pytest.mark.asyncio
async def test_delete_completed_job(user_client, db):
    job = JobRecord(
        id="del-complete",
        user_id="user-1",
        source_type="youtube",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.delete("/api/jobs/del-complete")
    assert res.status_code == 200

    res = await user_client.get("/api/jobs/del-complete")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_delete_failed_job(user_client, db):
    job = JobRecord(
        id="del-failed",
        user_id="user-1",
        source_type="youtube",
        status="failed",
        error="Something broke",
    )
    db.add(job)
    await db.commit()

    res = await user_client.delete("/api/jobs/del-failed")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_cannot_delete_running_job(user_client, db):
    job = JobRecord(
        id="del-running",
        user_id="user-1",
        source_type="youtube",
        status="transcribing",
    )
    db.add(job)
    await db.commit()

    res = await user_client.delete("/api/jobs/del-running")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_cannot_delete_other_users_job(user_client, db):
    job = JobRecord(
        id="del-other",
        user_id="other-user",
        source_type="youtube",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.delete("/api/jobs/del-other")
    assert res.status_code == 404
