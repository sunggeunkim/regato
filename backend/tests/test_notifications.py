import pytest
from app.db_models import Project

@pytest.mark.asyncio
async def test_set_webhook(user_client, db):
    project = Project(id="wh-proj-1", user_id="user-1", name="Webhook Test")
    db.add(project)
    await db.commit()

    res = await user_client.post("/api/projects/wh-proj-1/webhook", json={"url": "https://example.com/hook"})
    assert res.status_code == 200
    assert res.json()["url"] == "https://example.com/hook"

@pytest.mark.asyncio
async def test_get_webhook(user_client, db):
    project = Project(id="wh-proj-2", user_id="user-1", name="Webhook Test 2")
    db.add(project)
    await db.commit()

    await user_client.post("/api/projects/wh-proj-2/webhook", json={"url": "https://example.com/hook2"})

    res = await user_client.get("/api/projects/wh-proj-2/webhook")
    assert res.status_code == 200
    assert res.json()["webhook"]["url"] == "https://example.com/hook2"

@pytest.mark.asyncio
async def test_delete_webhook(user_client, db):
    project = Project(id="wh-proj-3", user_id="user-1", name="Webhook Test 3")
    db.add(project)
    await db.commit()

    await user_client.post("/api/projects/wh-proj-3/webhook", json={"url": "https://example.com/hook3"})

    res = await user_client.delete("/api/projects/wh-proj-3/webhook")
    assert res.status_code == 200

    res = await user_client.get("/api/projects/wh-proj-3/webhook")
    assert res.json()["webhook"] is None

@pytest.mark.asyncio
async def test_webhook_requires_auth(anon_client):
    res = await anon_client.get("/api/projects/any/webhook")
    assert res.status_code == 401
