import pytest


@pytest.mark.asyncio
async def test_create_and_list_projects(user_client):
    # Create
    res = await user_client.post(
        "/api/projects",
        json={"name": "My Project", "description": "desc"},
    )
    assert res.status_code == 200
    project = res.json()
    assert project["name"] == "My Project"
    project_id = project["id"]

    # List
    res = await user_client.get("/api/projects")
    assert res.status_code == 200
    projects = res.json()["projects"]
    assert len(projects) == 1
    assert projects[0]["id"] == project_id

    # Get
    res = await user_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 200
    assert res.json()["name"] == "My Project"


@pytest.mark.asyncio
async def test_update_project(user_client):
    res = await user_client.post("/api/projects", json={"name": "Original"})
    project_id = res.json()["id"]

    res = await user_client.patch(
        f"/api/projects/{project_id}",
        json={"name": "Updated"},
    )
    assert res.status_code == 200

    res = await user_client.get(f"/api/projects/{project_id}")
    assert res.json()["name"] == "Updated"


@pytest.mark.asyncio
async def test_delete_project(user_client):
    res = await user_client.post("/api/projects", json={"name": "ToDelete"})
    project_id = res.json()["id"]

    res = await user_client.delete(f"/api/projects/{project_id}")
    assert res.status_code == 200

    res = await user_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_projects_require_auth(anon_client):
    res = await anon_client.get("/api/projects")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_pending_user_cannot_access_projects(pending_client):
    res = await pending_client.get("/api/projects")
    assert res.status_code == 403
