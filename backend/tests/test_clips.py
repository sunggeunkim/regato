import pytest

from app.db_models import JobRecord


@pytest.mark.asyncio
async def test_get_clips_empty(user_client, db):
    job = JobRecord(id="clip-job-1", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/clip-job-1/clips")
    assert res.status_code == 200
    assert res.json()["clips"] == []


@pytest.mark.asyncio
async def test_get_clips_with_data(user_client, db):
    from app.db_models import ClipRecord, ClipExportRecord

    job = JobRecord(id="clip-job-2", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id="clip-1",
        job_id="clip-job-2",
        index=0,
        title="Great Clip",
        description="A great clip",
        start_time=10.0,
        end_time=40.0,
        duration=30.0,
        virality_score=8,
        reasoning="Very engaging",
        preview_url="/api/clips/clip-job-2/clip_001_captioned.mp4",
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        id="export-1",
        clip_id="clip-1",
        platform="youtube",
        filename="clip_001_youtube.mp4",
        file_size_bytes=1024000,
        download_url="/api/clips/clip-job-2/clip_001_youtube.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.get("/api/jobs/clip-job-2/clips")
    assert res.status_code == 200
    clips = res.json()["clips"]
    assert len(clips) == 1
    assert clips[0]["title"] == "Great Clip"
    assert clips[0]["virality_score"] == 8
    assert len(clips[0]["exports"]) == 1
    assert clips[0]["exports"][0]["platform"] == "youtube"


@pytest.mark.asyncio
async def test_get_clips_not_owned(user_client, db):
    job = JobRecord(id="clip-job-3", user_id="other-user", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/clip-job-3/clips")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_admin_can_access_any_clips(admin_client, db):
    job = JobRecord(id="clip-job-4", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await admin_client.get("/api/jobs/clip-job-4/clips")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_clips_require_auth(anon_client):
    res = await anon_client.get("/api/jobs/any/clips")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_download_clip_not_found(user_client, db):
    job = JobRecord(id="clip-job-5", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/clips/clip-job-5/nonexistent.mp4")
    assert res.status_code == 404
