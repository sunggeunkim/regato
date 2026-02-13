import json

import pytest

from app.db_models import JobRecord, Project


@pytest.mark.asyncio
async def test_create_manual_job(user_client):
    """Manual mode job creation with valid segments."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest"})
    project_id = res.json()["id"]

    segments = [
        {"start": 10, "end": 30, "title": "Clip 1"},
        {"start": 60, "end": 90},
    ]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps(segments),
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"

    # Verify job has manual mode and segments
    job_id = data["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    job = res.json()
    assert job["mode"] == "manual"
    assert job["manual_segments"] is not None
    assert len(job["manual_segments"]) == 2


@pytest.mark.asyncio
async def test_manual_mode_requires_segments(user_client):
    """Manual mode without segments should fail."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest2"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
        },
    )
    assert res.status_code == 400
    assert "manual_segments" in res.json()["detail"]


@pytest.mark.asyncio
async def test_invalid_segments_end_before_start(user_client):
    """Segments with end <= start should fail."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest3"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([{"start": 30, "end": 10}]),
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_invalid_segments_bad_json(user_client):
    """Invalid JSON in manual_segments should fail."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest4"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": "not valid json",
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_invalid_segments_missing_fields(user_client):
    """Segments missing start or end should fail."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest5"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([{"start": 10}]),
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_invalid_segments_empty_array(user_client):
    """Empty segments array should fail."""
    res = await user_client.post("/api/projects", json={"name": "ManualTest6"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([]),
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_ai_mode_with_custom_prompt(user_client):
    """AI mode with custom prompt creates a prompt version."""
    res = await user_client.post("/api/projects", json={"name": "AITest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "ai",
            "system_prompt": "Custom AI prompt for testing",
            "min_clip_duration": "20",
            "max_clip_duration": "45",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    # Verify job has prompt version
    res = await user_client.get(f"/api/jobs/{job_id}")
    job = res.json()
    assert job["mode"] == "ai"
    assert job["prompt_version"] is not None
    assert job["prompt_version"]["version"] == 1
    assert job["prompt_version"]["min_clip_duration"] == 20
    assert job["prompt_version"]["max_clip_duration"] == 45

    # Verify prompt version was created in the project
    res = await user_client.get(f"/api/projects/{project_id}/prompts")
    prompts = res.json()["prompts"]
    assert len(prompts) == 1
    assert prompts[0]["system_prompt"] == "Custom AI prompt for testing"


@pytest.mark.asyncio
async def test_ai_mode_invalid_duration(user_client):
    """AI mode with min >= max duration should fail."""
    res = await user_client.post("/api/projects", json={"name": "AITest2"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "ai",
            "system_prompt": "test",
            "min_clip_duration": "60",
            "max_clip_duration": "30",
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_invalid_mode(user_client):
    """Invalid mode value should fail."""
    res = await user_client.post("/api/projects", json={"name": "ModeTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "invalid",
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_default_mode_is_ai(user_client, db):
    """Jobs without explicit mode default to AI."""
    job = JobRecord(
        id="job-default-mode",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/job-default-mode")
    assert res.status_code == 200
    assert res.json()["mode"] == "ai"
