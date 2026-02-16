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
    assert data["user_prompt"] is None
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


# --- User prompt tests ---


@pytest.mark.asyncio
async def test_create_prompt_with_user_prompt(user_client):
    """Create a prompt version with a user_prompt field."""
    res = await user_client.post("/api/projects", json={"name": "UserPromptTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "Base system prompt",
            "user_prompt": "Focus on funny moments and avoid profanity",
            "min_clip_duration": 10,
            "max_clip_duration": 45,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 1
    assert data["user_prompt"] == "Focus on funny moments and avoid profanity"
    assert data["system_prompt"] == "Base system prompt"


@pytest.mark.asyncio
async def test_create_prompt_without_user_prompt(user_client):
    """User prompt is optional and defaults to None."""
    res = await user_client.post("/api/projects", json={"name": "NoUserPrompt"})
    project_id = res.json()["id"]

    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "System only",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["user_prompt"] is None


@pytest.mark.asyncio
async def test_user_prompt_preserved_in_listing(user_client):
    """User prompt should be included in prompt version listings."""
    res = await user_client.post("/api/projects", json={"name": "ListCheck"})
    project_id = res.json()["id"]

    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "sys",
            "user_prompt": "custom instructions",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )

    res = await user_client.get(f"/api/projects/{project_id}/prompts")
    assert res.status_code == 200
    prompts = res.json()["prompts"]
    assert len(prompts) == 1
    assert prompts[0]["user_prompt"] == "custom instructions"


@pytest.mark.asyncio
async def test_user_prompt_max_length_validation(user_client):
    """User prompt exceeding 2000 chars should be rejected."""
    res = await user_client.post("/api/projects", json={"name": "LengthTest"})
    project_id = res.json()["id"]

    long_prompt = "x" * 2001
    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "sys",
            "user_prompt": long_prompt,
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 422  # Pydantic validation error


# --- Prompt Preset tests ---


@pytest.mark.asyncio
async def test_create_and_list_presets(user_client):
    """Create personal presets and list them."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "Funny Clips",
            "description": "Focus on humor",
            "user_prompt": "Only select segments that are funny or humorous",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "Funny Clips"
    assert data["is_global"] is False
    preset_id = data["id"]

    # List presets
    res = await user_client.get("/api/prompt-presets")
    assert res.status_code == 200
    presets = res.json()["presets"]
    assert len(presets) == 1
    assert presets[0]["id"] == preset_id


@pytest.mark.asyncio
async def test_get_preset_by_id(user_client):
    """Get a specific preset by ID."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "Educational",
            "user_prompt": "Select clips that teach something",
        },
    )
    preset_id = res.json()["id"]

    res = await user_client.get(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 200
    assert res.json()["name"] == "Educational"


@pytest.mark.asyncio
async def test_update_preset(user_client):
    """Update a preset's fields."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "Original",
            "user_prompt": "Original prompt",
        },
    )
    preset_id = res.json()["id"]

    res = await user_client.patch(
        f"/api/prompt-presets/{preset_id}",
        json={"name": "Updated", "user_prompt": "New instructions"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "Updated"
    assert data["user_prompt"] == "New instructions"


@pytest.mark.asyncio
async def test_delete_preset(user_client):
    """Delete a preset."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "ToDelete",
            "user_prompt": "Will be deleted",
        },
    )
    preset_id = res.json()["id"]

    res = await user_client.delete(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 200

    res = await user_client.get(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_global_preset_requires_admin(user_client):
    """Non-admin users cannot create global presets."""
    res = await user_client.post(
        "/api/prompt-presets/global",
        json={
            "name": "Global Test",
            "user_prompt": "Should fail",
        },
    )
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_admin_creates_global_preset(admin_client):
    """Admins can create global presets."""
    res = await admin_client.post(
        "/api/prompt-presets/global",
        json={
            "name": "Viral Content",
            "description": "Focus on viral potential",
            "user_prompt": "Prioritize segments with shock value or surprising revelations",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["is_global"] is True
    assert data["name"] == "Viral Content"


@pytest.mark.asyncio
async def test_global_presets_visible_to_all_users(admin_client, user_client):
    """Global presets should be visible to all approved users."""
    res = await admin_client.post(
        "/api/prompt-presets/global",
        json={
            "name": "Shared Preset",
            "user_prompt": "This is shared",
        },
    )
    assert res.status_code == 200
    preset_id = res.json()["id"]

    # Regular user can see it
    res = await user_client.get("/api/prompt-presets")
    assert res.status_code == 200
    preset_ids = [p["id"] for p in res.json()["presets"]]
    assert preset_id in preset_ids

    # Regular user can get it by ID
    res = await user_client.get(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_preset_isolation_between_users(user_client, admin_client):
    """Users cannot see other users' personal presets."""
    # User creates a personal preset
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "My Private Preset",
            "user_prompt": "Private instructions",
        },
    )
    preset_id = res.json()["id"]

    # Admin cannot see user's personal preset by ID
    res = await admin_client.get(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_cannot_update_others_preset(user_client, admin_client):
    """Users cannot update presets they don't own."""
    res = await admin_client.post(
        "/api/prompt-presets",
        json={
            "name": "Admin Preset",
            "user_prompt": "Admin only",
        },
    )
    preset_id = res.json()["id"]

    res = await user_client.patch(
        f"/api/prompt-presets/{preset_id}",
        json={"name": "Hacked"},
    )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_cannot_delete_others_preset(user_client, admin_client):
    """Users cannot delete presets they don't own."""
    res = await admin_client.post(
        "/api/prompt-presets",
        json={
            "name": "Admin Preset",
            "user_prompt": "Don't delete me",
        },
    )
    preset_id = res.json()["id"]

    res = await user_client.delete(f"/api/prompt-presets/{preset_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_preset_requires_auth(anon_client):
    """Unauthenticated users cannot access presets."""
    res = await anon_client.get("/api/prompt-presets")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_preset_validation_empty_name(user_client):
    """Preset name cannot be empty."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "",
            "user_prompt": "Some prompt",
        },
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_preset_validation_empty_user_prompt(user_client):
    """Preset user_prompt cannot be empty."""
    res = await user_client.post(
        "/api/prompt-presets",
        json={
            "name": "Valid Name",
            "user_prompt": "",
        },
    )
    assert res.status_code == 422
