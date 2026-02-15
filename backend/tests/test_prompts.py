import pytest


@pytest.mark.asyncio
async def test_latest_prompt_default(user_client):
    """When no prompt versions exist, return the default prompt."""
    # Create project first
    res = await user_client.post("/api/projects", json={"name": "PromptTest"})
    project_id = res.json()["id"]

    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 0
    assert data["id"] is None
    assert data["min_clip_duration"] == 15
    assert data["max_clip_duration"] == 60
    assert "social media content strategist" in data["system_prompt"]


@pytest.mark.asyncio
async def test_create_and_list_prompts(user_client):
    """Create two prompt versions and verify listing order."""
    res = await user_client.post("/api/projects", json={"name": "PromptTest2"})
    project_id = res.json()["id"]

    # Create v1
    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "Custom prompt v1",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 1
    assert data["system_prompt"] == "Custom prompt v1"

    # Create v2
    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "Custom prompt v2",
            "min_clip_duration": 20,
            "max_clip_duration": 45,
        },
    )
    assert res.status_code == 200
    assert res.json()["version"] == 2

    # List all — newest first
    res = await user_client.get(f"/api/projects/{project_id}/prompts")
    assert res.status_code == 200
    prompts = res.json()["prompts"]
    assert len(prompts) == 2
    assert prompts[0]["version"] == 2
    assert prompts[1]["version"] == 1


@pytest.mark.asyncio
async def test_get_specific_version(user_client):
    """Get a specific prompt version by number."""
    res = await user_client.post("/api/projects", json={"name": "PromptTest3"})
    project_id = res.json()["id"]

    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={"system_prompt": "First version", "min_clip_duration": 10, "max_clip_duration": 40},
    )

    res = await user_client.get(f"/api/projects/{project_id}/prompts/1")
    assert res.status_code == 200
    assert res.json()["system_prompt"] == "First version"

    # Nonexistent version
    res = await user_client.get(f"/api/projects/{project_id}/prompts/99")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_latest_prompt_after_creation(user_client):
    """Latest should return the newest version."""
    res = await user_client.post("/api/projects", json={"name": "PromptTest4"})
    project_id = res.json()["id"]

    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={"system_prompt": "v1", "min_clip_duration": 10, "max_clip_duration": 30},
    )
    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={"system_prompt": "v2", "min_clip_duration": 15, "max_clip_duration": 60},
    )

    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 2
    assert data["system_prompt"] == "v2"


@pytest.mark.asyncio
async def test_prompt_validation_min_gte_max(user_client):
    """min_clip_duration must be less than max_clip_duration."""
    res = await user_client.post("/api/projects", json={"name": "PromptVal"})
    project_id = res.json()["id"]

    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={"system_prompt": "test", "min_clip_duration": 60, "max_clip_duration": 30},
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_prompt_requires_auth(anon_client, user_client):
    """Unauthenticated users cannot access prompts."""
    res = await user_client.post("/api/projects", json={"name": "AuthTest"})
    project_id = res.json()["id"]

    res = await anon_client.get(f"/api/projects/{project_id}/prompts")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_prompt_project_isolation(user_client, admin_client):
    """Site admin can access any project's prompts (admin override)."""
    # Create project as regular user
    res = await user_client.post("/api/projects", json={"name": "UserProj"})
    project_id = res.json()["id"]

    # Admin CAN access this project's prompts (admin override)
    res = await admin_client.get(f"/api/projects/{project_id}/prompts")
    assert res.status_code == 200
