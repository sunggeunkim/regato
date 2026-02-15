import pytest
from app.db_models import Project, JobRecord

@pytest.mark.asyncio
async def test_analytics_overview(user_client, db):
    project = Project(id="an-proj-1", user_id="user-1", name="Analytics Test")
    db.add(project)
    await db.flush()
    job = JobRecord(id="an-job-1", user_id="user-1", project_id="an-proj-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/analytics/overview")
    assert res.status_code == 200
    data = res.json()
    assert "total_jobs" in data
    assert "total_clips" in data

@pytest.mark.asyncio
async def test_analytics_pipeline_times(user_client):
    res = await user_client.get("/api/analytics/pipeline-times")
    assert res.status_code == 200
    assert "stages" in res.json()

@pytest.mark.asyncio
async def test_analytics_storage(user_client):
    res = await user_client.get("/api/analytics/storage")
    assert res.status_code == 200
    assert "projects" in res.json()

@pytest.mark.asyncio
async def test_analytics_requires_auth(anon_client):
    res = await anon_client.get("/api/analytics/overview")
    assert res.status_code == 401
