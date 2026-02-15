import pytest
from app.db_models import Project, PromptVersion

@pytest.mark.asyncio
async def test_ab_test_requires_two_prompts(user_client, db):
    project = Project(id="ab-proj-1", user_id="user-1", name="AB Test")
    db.add(project)
    await db.commit()

    res = await user_client.post("/api/jobs/ab-test", json={
        "source": "https://youtube.com/watch?v=test",
        "prompt_version_ids": ["one"],
        "project_id": "ab-proj-1",
    })
    assert res.status_code == 400

@pytest.mark.asyncio
async def test_ab_test_invalid_prompt_ids(user_client, db):
    project = Project(id="ab-proj-2", user_id="user-1", name="AB Test 2")
    db.add(project)
    await db.commit()

    res = await user_client.post("/api/jobs/ab-test", json={
        "source": "https://youtube.com/watch?v=test",
        "prompt_version_ids": ["nonexistent1", "nonexistent2"],
        "project_id": "ab-proj-2",
    })
    assert res.status_code == 400

@pytest.mark.asyncio
async def test_ab_test_requires_auth(anon_client):
    res = await anon_client.post("/api/jobs/ab-test", json={
        "source": "https://youtube.com/watch?v=test",
        "prompt_version_ids": ["a", "b"],
        "project_id": "any",
    })
    assert res.status_code == 401
