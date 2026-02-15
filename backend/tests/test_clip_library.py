import pytest

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project, Tag, job_tags


async def _setup_clip(db, job_id, clip_id, user_id="user-1", project_id=None,
                      title="Clip Title", virality=7, duration=30.0, platform="instagram"):
    """Helper to create a completed job with one clip and one export."""
    job = JobRecord(
        id=job_id, user_id=user_id, source_type="youtube", status="complete",
        project_id=project_id,
    )
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id=clip_id, job_id=job_id, index=0, title=title,
        description="A clip", start_time=0, end_time=duration,
        duration=duration, virality_score=virality, reasoning="Good",
        preview_url=f"/api/clips/{job_id}/preview.mp4",
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        id=f"exp-{clip_id}", clip_id=clip_id, platform=platform,
        filename="clip.mp4", file_size_bytes=1024,
        download_url=f"/api/clips/{job_id}/clip.mp4",
    )
    db.add(export)
    await db.commit()


@pytest.mark.asyncio
async def test_clip_library_empty(user_client):
    res = await user_client.get("/api/clip-library")
    assert res.status_code == 200
    data = res.json()
    assert data["clips"] == []
    assert data["total"] == 0


@pytest.mark.asyncio
async def test_clip_library_returns_clips(user_client, db):
    await _setup_clip(db, "lib-job-1", "lib-clip-1", title="Amazing Clip")

    res = await user_client.get("/api/clip-library")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["clips"][0]["title"] == "Amazing Clip"
    assert data["clips"][0]["job"]["id"] == "lib-job-1"


@pytest.mark.asyncio
async def test_clip_library_search(user_client, db):
    await _setup_clip(db, "lib-job-2", "lib-clip-2", title="Funny Cat")
    await _setup_clip(db, "lib-job-3", "lib-clip-3", title="Serious News")

    res = await user_client.get("/api/clip-library?search=funny")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["clips"][0]["title"] == "Funny Cat"


@pytest.mark.asyncio
async def test_clip_library_filter_by_project(user_client, db):
    project = Project(id="lib-proj-1", user_id="user-1", name="Proj A")
    db.add(project)
    await db.commit()

    await _setup_clip(db, "lib-job-4", "lib-clip-4", project_id="lib-proj-1")
    await _setup_clip(db, "lib-job-5", "lib-clip-5", project_id=None)

    res = await user_client.get("/api/clip-library?project_id=lib-proj-1")
    assert res.status_code == 200
    assert res.json()["total"] == 1


@pytest.mark.asyncio
async def test_clip_library_filter_by_platform(user_client, db):
    await _setup_clip(db, "lib-job-6", "lib-clip-6", platform="tiktok")
    await _setup_clip(db, "lib-job-7", "lib-clip-7", platform="instagram")

    res = await user_client.get("/api/clip-library?platform=tiktok")
    assert res.status_code == 200
    assert res.json()["total"] == 1


@pytest.mark.asyncio
async def test_clip_library_sort_by_virality(user_client, db):
    await _setup_clip(db, "lib-job-8", "lib-clip-8", virality=3, title="Low")
    await _setup_clip(db, "lib-job-9", "lib-clip-9", virality=9, title="High")

    res = await user_client.get("/api/clip-library?sort_by=virality&sort_order=desc")
    assert res.status_code == 200
    clips = res.json()["clips"]
    assert len(clips) == 2
    assert clips[0]["virality_score"] == 9
    assert clips[1]["virality_score"] == 3


@pytest.mark.asyncio
async def test_clip_library_pagination(user_client, db):
    for i in range(5):
        await _setup_clip(db, f"lib-pag-job-{i}", f"lib-pag-clip-{i}", title=f"Clip {i}")

    res = await user_client.get("/api/clip-library?page=1&per_page=2")
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 5
    assert len(data["clips"]) == 2
    assert data["page"] == 1

    res = await user_client.get("/api/clip-library?page=3&per_page=2")
    data = res.json()
    assert len(data["clips"]) == 1


@pytest.mark.asyncio
async def test_clip_library_user_isolation(user_client, db):
    await _setup_clip(db, "lib-iso-job-1", "lib-iso-clip-1", user_id="user-1")
    await _setup_clip(db, "lib-iso-job-2", "lib-iso-clip-2", user_id="other-user")

    res = await user_client.get("/api/clip-library")
    assert res.status_code == 200
    assert res.json()["total"] == 1


@pytest.mark.asyncio
async def test_clip_library_only_complete_jobs(user_client, db):
    # Complete job
    await _setup_clip(db, "lib-st-job-1", "lib-st-clip-1")

    # Non-complete job
    job = JobRecord(id="lib-st-job-2", user_id="user-1", source_type="youtube", status="transcribing")
    db.add(job)
    await db.flush()
    clip = ClipRecord(
        id="lib-st-clip-2", job_id="lib-st-job-2", index=0, title="Incomplete",
        description="A clip", start_time=0, end_time=30, duration=30,
        virality_score=5, reasoning="Test", preview_url="/preview.mp4",
    )
    db.add(clip)
    await db.commit()

    res = await user_client.get("/api/clip-library")
    assert res.status_code == 200
    assert res.json()["total"] == 1


@pytest.mark.asyncio
async def test_clip_library_requires_auth(anon_client):
    res = await anon_client.get("/api/clip-library")
    assert res.status_code == 401
