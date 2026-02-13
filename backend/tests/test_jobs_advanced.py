import pytest

from app.db_models import JobRecord, Tag, ClipRecord, ClipExportRecord


@pytest.mark.asyncio
async def test_list_jobs_pagination(user_client, db):
    for i in range(25):
        job = JobRecord(
            id=f"paginate-{i:03d}",
            user_id="user-1",
            source_type="youtube",
            status="complete",
        )
        db.add(job)
    await db.commit()

    # Default page size is 20
    res = await user_client.get("/api/jobs")
    data = res.json()
    assert data["total"] == 25
    assert len(data["jobs"]) == 20
    assert data["page"] == 1
    assert data["per_page"] == 20

    # Page 2
    res = await user_client.get("/api/jobs?page=2")
    data = res.json()
    assert len(data["jobs"]) == 5


@pytest.mark.asyncio
async def test_list_jobs_filter_by_project(user_client, db):
    from app.db_models import Project

    project = Project(id="filter-proj", user_id="user-1", name="Filter Project")
    db.add(project)
    await db.flush()

    job1 = JobRecord(id="proj-job-1", user_id="user-1", source_type="youtube", project_id="filter-proj", status="complete")
    job2 = JobRecord(id="proj-job-2", user_id="user-1", source_type="youtube", project_id=None, status="complete")
    db.add_all([job1, job2])
    await db.commit()

    res = await user_client.get("/api/jobs?project_id=filter-proj")
    jobs = res.json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["id"] == "proj-job-1"


@pytest.mark.asyncio
async def test_list_jobs_filter_by_tag(user_client, db):
    tag = Tag(id="filter-tag", user_id="user-1", name="important")
    db.add(tag)

    job1 = JobRecord(id="tagged-job", user_id="user-1", source_type="youtube", status="complete")
    job2 = JobRecord(id="untagged-job", user_id="user-1", source_type="youtube", status="complete")
    db.add_all([job1, job2])
    await db.commit()

    # Tag only job1
    await user_client.post("/api/jobs/tagged-job/tags", json={"tag_id": "filter-tag"})

    res = await user_client.get("/api/jobs?tag=filter-tag")
    jobs = res.json()["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["id"] == "tagged-job"


@pytest.mark.asyncio
async def test_get_job_includes_clips_and_exports(user_client, db):
    job = JobRecord(id="full-job", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id="full-clip",
        job_id="full-job",
        index=0,
        title="Full Clip",
        start_time=0,
        end_time=30,
        duration=30,
        virality_score=9,
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        id="full-export",
        clip_id="full-clip",
        platform="instagram",
        filename="clip_001_instagram.mp4",
        file_size_bytes=512000,
        download_url="/api/clips/full-job/clip_001_instagram.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.get("/api/jobs/full-job")
    data = res.json()
    assert len(data["clips"]) == 1
    assert data["clips"][0]["title"] == "Full Clip"
    assert data["clips"][0]["virality_score"] == 9
    assert len(data["clips"][0]["exports"]) == 1
    assert data["clips"][0]["exports"][0]["platform"] == "instagram"


@pytest.mark.asyncio
async def test_get_job_includes_project(user_client, db):
    from app.db_models import Project

    project = Project(id="detail-proj", user_id="user-1", name="My Project")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="proj-detail-job",
        user_id="user-1",
        source_type="upload",
        source_filename="video.mp4",
        project_id="detail-proj",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/proj-detail-job")
    data = res.json()
    assert data["project"] is not None
    assert data["project"]["name"] == "My Project"


@pytest.mark.asyncio
async def test_admin_invalid_role(admin_client, db):
    from app.db_models import User

    user = User(
        id="invalid-role-user",
        email="invalid@test.com",
        name="Invalid",
        google_id="google-invalid",
        role="pending",
    )
    db.add(user)
    await db.commit()

    res = await admin_client.patch(
        "/api/admin/users/invalid-role-user",
        json={"role": "superadmin"},
    )
    assert res.status_code == 400
