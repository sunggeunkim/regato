import pytest
from app.db_models import Project, User

@pytest.mark.asyncio
async def test_invite_member(user_client, db):
    project = Project(id="collab-proj-1", user_id="user-1", name="Collab Test")
    db.add(project)
    user2 = User(id="user-2", email="member@test.com", name="Member", google_id="google-member", role="approved")
    db.add(user2)
    await db.commit()

    res = await user_client.post("/api/projects/collab-proj-1/members", json={"email": "member@test.com", "role": "editor"})
    assert res.status_code == 200

@pytest.mark.asyncio
async def test_list_members(user_client, db):
    project = Project(id="collab-proj-2", user_id="user-1", name="Collab Test 2")
    db.add(project)
    user2 = User(id="user-3", email="m2@test.com", name="Member2", google_id="google-m2", role="approved")
    db.add(user2)
    await db.commit()

    await user_client.post("/api/projects/collab-proj-2/members", json={"email": "m2@test.com", "role": "viewer"})

    res = await user_client.get("/api/projects/collab-proj-2/members")
    assert res.status_code == 200
    assert len(res.json()["members"]) >= 1

@pytest.mark.asyncio
async def test_remove_member(user_client, db):
    project = Project(id="collab-proj-3", user_id="user-1", name="Collab Test 3")
    db.add(project)
    user2 = User(id="user-4", email="m3@test.com", name="Member3", google_id="google-m3", role="approved")
    db.add(user2)
    await db.commit()

    add_res = await user_client.post("/api/projects/collab-proj-3/members", json={"email": "m3@test.com", "role": "viewer"})
    mid = add_res.json()["id"]

    res = await user_client.delete(f"/api/projects/collab-proj-3/members/{mid}")
    assert res.status_code == 200

@pytest.mark.asyncio
async def test_collaboration_requires_auth(anon_client):
    res = await anon_client.get("/api/projects/any/members")
    assert res.status_code == 401
