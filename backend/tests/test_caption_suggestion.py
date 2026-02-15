import pytest
from app.db_models import Project, JobRecord, ClipRecord

@pytest.mark.asyncio
async def test_suggest_caption_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/suggest-caption", json={"platform": "instagram"})
    assert res.status_code == 404

@pytest.mark.asyncio
async def test_suggest_caption_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/suggest-caption", json={"platform": "instagram"})
    assert res.status_code == 401
