import json
import pytest
from app.db_models import Project, JobRecord
from app.config import settings

@pytest.mark.asyncio
async def test_translate_missing_language(user_client, db):
    project = Project(id="tl-proj-1", user_id="user-1", name="Translate Test")
    db.add(project)
    await db.flush()
    job = JobRecord(id="tl-job-1", user_id="user-1", project_id="tl-proj-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/tl-job-1/translate", json={})
    assert res.status_code in (400, 404)

@pytest.mark.asyncio
async def test_translate_no_transcript(user_client, db):
    project = Project(id="tl-proj-2", user_id="user-1", name="Translate Test 2")
    db.add(project)
    await db.flush()
    job = JobRecord(id="tl-job-2", user_id="user-1", project_id="tl-proj-2", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/tl-job-2/translate", json={"target_language": "Spanish"})
    assert res.status_code == 404

@pytest.mark.asyncio
async def test_translate_requires_auth(anon_client):
    res = await anon_client.post("/api/jobs/any/translate", json={"target_language": "Spanish"})
    assert res.status_code == 401
