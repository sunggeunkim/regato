import pytest

from app.db_models import ClipExportRecord, ClipRecord, JobRecord


def _make_clip(job_id, clip_id, index):
    return ClipRecord(
        id=clip_id,
        job_id=job_id,
        index=index,
        title=f"Clip {index}",
        description=f"Description {index}",
        start_time=index * 30.0,
        end_time=(index + 1) * 30.0,
        duration=30.0,
        virality_score=7,
        reasoning="Engaging",
        preview_url=f"/api/clips/{job_id}/clip_{index + 1:03d}_captioned.mp4",
    )


@pytest.mark.asyncio
async def test_delete_single_clip(user_client, db):
    job = JobRecord(id="del-job-1", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    db.add(_make_clip("del-job-1", "del-clip-1", 0))
    db.add(_make_clip("del-job-1", "del-clip-2", 1))
    await db.commit()

    res = await user_client.post("/api/clips/delete", json={"clip_ids": ["del-clip-1"]})
    assert res.status_code == 200
    assert res.json()["deleted"] == 1

    # Remaining clip should still exist
    res = await user_client.get("/api/jobs/del-job-1/clips")
    assert len(res.json()["clips"]) == 1
    assert res.json()["clips"][0]["id"] == "del-clip-2"


@pytest.mark.asyncio
async def test_delete_multiple_clips(user_client, db):
    job = JobRecord(id="del-job-2", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    db.add(_make_clip("del-job-2", "del-clip-a", 0))
    db.add(_make_clip("del-job-2", "del-clip-b", 1))
    db.add(_make_clip("del-job-2", "del-clip-c", 2))
    await db.commit()

    res = await user_client.post("/api/clips/delete", json={"clip_ids": ["del-clip-a", "del-clip-c"]})
    assert res.status_code == 200
    assert res.json()["deleted"] == 2

    res = await user_client.get("/api/jobs/del-job-2/clips")
    assert len(res.json()["clips"]) == 1
    assert res.json()["clips"][0]["id"] == "del-clip-b"


@pytest.mark.asyncio
async def test_delete_clip_not_owned(user_client, db):
    job = JobRecord(id="del-job-3", user_id="other-user", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    db.add(_make_clip("del-job-3", "del-clip-x", 0))
    await db.commit()

    res = await user_client.post("/api/clips/delete", json={"clip_ids": ["del-clip-x"]})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_delete_clip_not_found(user_client):
    res = await user_client.post("/api/clips/delete", json={"clip_ids": ["nonexistent-id"]})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_delete_clips_empty_list(user_client):
    res = await user_client.post("/api/clips/delete", json={"clip_ids": []})
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_delete_clip_cascades_exports(user_client, db):
    from sqlalchemy import select

    job = JobRecord(id="del-job-4", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()

    db.add(_make_clip("del-job-4", "del-clip-exp", 0))
    await db.flush()

    export = ClipExportRecord(
        id="del-export-1",
        clip_id="del-clip-exp",
        platform="youtube",
        filename="clip_001_youtube.mp4",
        file_size_bytes=1024000,
        download_url="/api/clips/del-job-4/clip_001_youtube.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.post("/api/clips/delete", json={"clip_ids": ["del-clip-exp"]})
    assert res.status_code == 200

    # Verify export record is also gone
    result = await db.execute(select(ClipExportRecord).where(ClipExportRecord.id == "del-export-1"))
    assert result.scalar_one_or_none() is None
