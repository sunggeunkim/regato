import pytest
from app.db_models import Project

@pytest.mark.asyncio
async def test_create_template(user_client, db):
    project = Project(id="tpl-proj-1", user_id="user-1", name="Template Test")
    db.add(project)
    await db.commit()

    res = await user_client.post("/api/projects/tpl-proj-1/templates", json={
        "name": "My Template",
        "platforms": "instagram,youtube",
        "mode": "ai",
        "min_clip_duration": 10,
        "max_clip_duration": 45,
    })
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "My Template"
    assert data["platforms"] == ["instagram", "youtube"]

@pytest.mark.asyncio
async def test_list_templates(user_client, db):
    project = Project(id="tpl-proj-2", user_id="user-1", name="Template Test 2")
    db.add(project)
    await db.commit()

    await user_client.post("/api/projects/tpl-proj-2/templates", json={"name": "T1"})
    await user_client.post("/api/projects/tpl-proj-2/templates", json={"name": "T2"})

    res = await user_client.get("/api/projects/tpl-proj-2/templates")
    assert res.status_code == 200
    assert len(res.json()["templates"]) == 2

@pytest.mark.asyncio
async def test_get_template(user_client, db):
    project = Project(id="tpl-proj-3", user_id="user-1", name="Template Test 3")
    db.add(project)
    await db.commit()

    create_res = await user_client.post("/api/projects/tpl-proj-3/templates", json={"name": "My T"})
    tid = create_res.json()["id"]

    res = await user_client.get(f"/api/templates/{tid}")
    assert res.status_code == 200
    assert res.json()["name"] == "My T"

@pytest.mark.asyncio
async def test_update_template(user_client, db):
    project = Project(id="tpl-proj-4", user_id="user-1", name="Template Test 4")
    db.add(project)
    await db.commit()

    create_res = await user_client.post("/api/projects/tpl-proj-4/templates", json={"name": "Old"})
    tid = create_res.json()["id"]

    res = await user_client.patch(f"/api/templates/{tid}", json={"name": "New"})
    assert res.status_code == 200
    assert res.json()["name"] == "New"

@pytest.mark.asyncio
async def test_delete_template(user_client, db):
    project = Project(id="tpl-proj-5", user_id="user-1", name="Template Test 5")
    db.add(project)
    await db.commit()

    create_res = await user_client.post("/api/projects/tpl-proj-5/templates", json={"name": "Del"})
    tid = create_res.json()["id"]

    res = await user_client.delete(f"/api/templates/{tid}")
    assert res.status_code == 200

    res = await user_client.get("/api/projects/tpl-proj-5/templates")
    assert len(res.json()["templates"]) == 0

@pytest.mark.asyncio
async def test_template_requires_auth(anon_client):
    res = await anon_client.get("/api/projects/any/templates")
    assert res.status_code == 401
