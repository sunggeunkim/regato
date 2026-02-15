import pytest
from app.db_models import Project, JobRecord, ClipRecord, ClipExportRecord

@pytest.mark.asyncio
async def test_update_clip_title(user_client, db):
    project = Project(id="ce-proj-1", user_id="user-1", name="Clip Edit Test")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ce-job-1", user_id="user-1", project_id="ce-proj-1", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ce-clip-1", job_id="ce-job-1", index=0, title="Old Title", start_time=0, end_time=30, duration=30, virality_score=7)
    db.add(clip)
    await db.commit()

    res = await user_client.patch("/api/clips/ce-clip-1", json={"title": "New Title", "description": "Updated"})
    assert res.status_code == 200
    assert res.json()["title"] == "New Title"

@pytest.mark.asyncio
async def test_trim_clip(user_client, db):
    project = Project(id="ce-proj-2", user_id="user-1", name="Clip Trim Test")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ce-job-2", user_id="user-1", project_id="ce-proj-2", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ce-clip-2", job_id="ce-job-2", index=0, title="Trim", start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.post("/api/clips/ce-clip-2/trim", json={"start_time": 5, "end_time": 25})
    assert res.status_code == 200
    assert res.json()["start_time"] == 5.0
    assert res.json()["end_time"] == 25.0

@pytest.mark.asyncio
async def test_trim_clip_invalid(user_client, db):
    project = Project(id="ce-proj-3", user_id="user-1", name="Clip Trim Invalid")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ce-job-3", user_id="user-1", project_id="ce-proj-3", source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ce-clip-3", job_id="ce-job-3", index=0, title="T", start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.post("/api/clips/ce-clip-3/trim", json={"start_time": 25, "end_time": 5})
    assert res.status_code == 400

@pytest.mark.asyncio
async def test_clip_not_found(user_client):
    res = await user_client.patch("/api/clips/nonexistent", json={"title": "X"})
    assert res.status_code == 404

@pytest.mark.asyncio
async def test_clip_edit_requires_auth(anon_client):
    res = await anon_client.patch("/api/clips/any", json={"title": "X"})
    assert res.status_code == 401
