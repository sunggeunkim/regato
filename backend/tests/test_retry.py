import pytest

from app.db_models import JobRecord, ClipRecord, ClipExportRecord


@pytest.mark.asyncio
async def test_retry_failed_job(user_client, db):
    job = JobRecord(
        id="retry-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Something went wrong",
        progress_percent=40,
        progress_message="Analyzing...",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/retry-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["job_id"] == "retry-job"
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_retry_clears_old_clips(user_client, db):
    job = JobRecord(
        id="retry-clips-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Failed during export",
    )
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id="old-clip",
        job_id="retry-clips-job",
        index=0,
        title="Old Clip",
        start_time=0,
        end_time=30,
        duration=30,
        virality_score=8,
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        id="old-export",
        clip_id="old-clip",
        platform="instagram",
        filename="clip_001_instagram.mp4",
        file_size_bytes=1024,
        download_url="/api/clips/retry-clips-job/clip_001_instagram.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.post("/api/jobs/retry-clips-job/retry")
    assert res.status_code == 200

    # Verify job was reset
    res = await user_client.get("/api/jobs/retry-clips-job")
    data = res.json()
    assert data["status"] == "queued"
    assert data["error"] is None
    assert data["progress_percent"] == 0
    assert len(data["clips"]) == 0


@pytest.mark.asyncio
async def test_can_retry_stuck_job_in_intermediate_state(user_client, db):
    # Jobs in intermediate states can be retried (useful if server restarts)
    job = JobRecord(
        id="stuck-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="transcribing",
        progress_percent=25,
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/stuck-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_can_retry_job_stuck_waiting_for_gpu(user_client, db):
    # A job queued behind the GPU is exactly what retry exists for, and the UI
    # offers the button for it.
    job = JobRecord(
        id="gpu-wait-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="waiting_for_gpu",
        progress_percent=15,
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/gpu-wait-job/retry")
    assert res.status_code == 200
    assert res.json()["status"] == "queued"


@pytest.mark.asyncio
async def test_can_retry_complete_job(user_client, db):
    # Completed jobs can be retried (useful for re-running with different settings)
    job = JobRecord(
        id="complete-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/complete-job/retry")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_cannot_retry_queued_job(user_client, db):
    job = JobRecord(
        id="queued-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="queued",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/queued-job/retry")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_cannot_retry_other_users_job(user_client, db):
    job = JobRecord(
        id="other-user-job",
        user_id="other-user-id",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="failed",
        error="Error",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/other-user-job/retry")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_retry_nonexistent_job(user_client):
    res = await user_client.post("/api/jobs/nonexistent/retry")
    assert res.status_code == 404


# --- Prompt details endpoint tests ---


@pytest.mark.asyncio
async def test_get_prompt_details_with_version(user_client, db):
    from app.db_models import Project, PromptVersion

    # Create project
    project = Project(id="proj-1", name="Test Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Create prompt version
    pv = PromptVersion(
        id="pv-1",
        project_id="proj-1",
        user_id="user-1",
        version=1,
        system_prompt="Custom system prompt",
        user_prompt="Custom instructions",
        min_clip_duration=20,
        max_clip_duration=45,
    )
    db.add(pv)
    await db.flush()

    # Create job with prompt version
    job = JobRecord(
        id="job-with-prompt",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id="proj-1",
        prompt_version_id="pv-1",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/job-with-prompt/prompt-details")
    assert res.status_code == 200
    data = res.json()
    assert data["system_prompt"] == "Custom system prompt"
    assert data["user_prompt"] == "Custom instructions"
    assert data["min_clip_duration"] == 20
    assert data["max_clip_duration"] == 45
    assert data["version"] == 1


@pytest.mark.asyncio
async def test_get_prompt_details_without_version(user_client, db):
    # Job without prompt version should return defaults
    job = JobRecord(
        id="job-no-prompt",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/job-no-prompt/prompt-details")
    assert res.status_code == 200
    data = res.json()
    assert "social media content strategist" in data["system_prompt"]
    assert data["user_prompt"] is None
    assert data["min_clip_duration"] == 30
    assert data["max_clip_duration"] == 60
    assert data["version"] is None


@pytest.mark.asyncio
async def test_get_prompt_details_requires_auth(anon_client, user_client, db):
    job = JobRecord(
        id="auth-test-job",
        user_id="user-1",
        source_type="youtube",
        status="complete",
    )
    db.add(job)
    await db.commit()

    res = await anon_client.get("/api/jobs/auth-test-job/prompt-details")
    assert res.status_code == 401


# --- Retry with new prompt tests ---


@pytest.mark.asyncio
async def test_retry_with_new_prompt_creates_new_job(user_client, db):
    from app.db_models import Project

    # Create project
    project = Project(id="proj-retry", name="Retry Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Create original job
    job = JobRecord(
        id="original-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="complete",
        title="Original Title",
        project_id="proj-retry",
        platforms="instagram,youtube",
    )
    db.add(job)
    await db.commit()

    # Retry with new prompt
    res = await user_client.post(
        "/api/jobs/original-job/retry-with-prompt",
        json={
            "system_prompt": "New system prompt",
            "user_prompt": "New instructions",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 200
    data = res.json()

    # New job should have different ID
    assert data["job_id"] != "original-job"
    assert data["status"] == "queued"
    assert data["title"] == "v1 - Original Title"
    assert data["prompt_version"]["version"] == 1
    assert data["prompt_version"]["min_clip_duration"] == 10
    assert data["prompt_version"]["max_clip_duration"] == 30

    # Original job should remain unchanged
    res = await user_client.get("/api/jobs/original-job")
    assert res.status_code == 200
    original = res.json()
    assert original["status"] == "complete"
    assert original["title"] == "Original Title"


@pytest.mark.asyncio
async def test_retry_with_prompt_version_based_title(user_client, db):
    from app.db_models import Project, PromptVersion

    # Create project
    project = Project(id="proj-title", name="Title Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Create existing prompt version v1
    pv1 = PromptVersion(
        id="pv-title-1",
        project_id="proj-title",
        user_id="user-1",
        version=1,
        system_prompt="First prompt",
        min_clip_duration=15,
        max_clip_duration=60,
    )
    db.add(pv1)
    await db.flush()

    # Create job with v1
    job = JobRecord(
        id="job-title",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        title="My Video",
        project_id="proj-title",
        prompt_version_id="pv-title-1",
    )
    db.add(job)
    await db.commit()

    # Retry creates v2
    res = await user_client.post(
        "/api/jobs/job-title/retry-with-prompt",
        json={
            "system_prompt": "Second prompt",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    assert res.json()["title"] == "v2 - My Video"
    assert res.json()["prompt_version"]["version"] == 2


@pytest.mark.asyncio
async def test_retry_with_prompt_strips_existing_version_prefix(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-strip", name="Strip Project", user_id="user-1")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="job-strip",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        title="v2 - Original Title",
        project_id="proj-strip",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-strip/retry-with-prompt",
        json={
            "system_prompt": "New prompt",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    # Should strip "v2 - " and add "v1 - "
    assert res.json()["title"] == "v1 - Original Title"


@pytest.mark.asyncio
async def test_retry_story_job_keeps_prompt_durations_at_default(user_client, db):
    """A story retry must not write story durations into the prompt history.

    The retry modal pre-fills its duration boxes from the job's prompt
    version, so a story job saved with 60/180 would echo those numbers back
    here and re-pollute what the upload form pre-fills for AI mode. The story
    range the retry actually runs with lives in the copied story_config.
    """
    import json

    from app.db_models import Project

    project = Project(id="proj-story-retry", name="Story Retry", user_id="user-1")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="story-retry-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="complete",
        title="Story Original",
        project_id="proj-story-retry",
        mode="story",
        story_config=json.dumps({"min_duration": 60, "max_duration": 180}),
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/story-retry-job/retry-with-prompt",
        json={
            "system_prompt": "Story prompt, second try",
            "min_clip_duration": 60,
            "max_clip_duration": 180,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["prompt_version"]["min_clip_duration"] == 30
    assert data["prompt_version"]["max_clip_duration"] == 60

    # The retried job still carries its story range where it belongs.
    res = await user_client.get(f"/api/jobs/{data['job_id']}")
    retried = res.json()
    assert retried["mode"] == "story"
    assert retried["story_config"]["min_duration"] == 60
    assert retried["story_config"]["max_duration"] == 180

    # And the project's latest prompt version pre-fills the AI default.
    res = await user_client.get("/api/projects/proj-story-retry/prompts/latest")
    latest = res.json()
    assert latest["min_clip_duration"] == 30
    assert latest["max_clip_duration"] == 60


@pytest.mark.asyncio
async def test_retry_with_prompt_deduplication(user_client, db):
    from app.db_models import Project, PromptVersion

    project = Project(id="proj-dedup", name="Dedup Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Create existing prompt version
    pv = PromptVersion(
        id="pv-dedup",
        project_id="proj-dedup",
        user_id="user-1",
        version=1,
        system_prompt="Same prompt",
        user_prompt="Same instructions",
        min_clip_duration=15,
        max_clip_duration=60,
    )
    db.add(pv)
    await db.flush()

    job = JobRecord(
        id="job-dedup",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id="proj-dedup",
        prompt_version_id="pv-dedup",
    )
    db.add(job)
    await db.commit()

    # Retry with identical prompt
    res = await user_client.post(
        "/api/jobs/job-dedup/retry-with-prompt",
        json={
            "system_prompt": "Same prompt",
            "user_prompt": "Same instructions",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    data = res.json()
    # Should reuse existing prompt version
    assert data["prompt_version"]["id"] == "pv-dedup"
    assert data["prompt_version"]["version"] == 1


@pytest.mark.asyncio
async def test_retry_with_prompt_validation_min_gte_max(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-val", name="Val Project", user_id="user-1")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="job-val",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id="proj-val",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-val/retry-with-prompt",
        json={
            "system_prompt": "Test",
            "min_clip_duration": 60,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 400
    assert "min_clip_duration must be less than max_clip_duration" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retry_with_prompt_validation_empty_system_prompt(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-empty", name="Empty Project", user_id="user-1")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="job-empty",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id="proj-empty",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-empty/retry-with-prompt",
        json={
            "system_prompt": "",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 400
    assert "system_prompt is required" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retry_with_prompt_validation_user_prompt_too_long(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-long", name="Long Project", user_id="user-1")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="job-long",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id="proj-long",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-long/retry-with-prompt",
        json={
            "system_prompt": "Test",
            "user_prompt": "x" * 2001,
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 400
    assert "2000 characters" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retry_with_prompt_only_for_terminal_states(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-running", name="Running Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Job is still running
    job = JobRecord(
        id="job-running",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="analyzing",
        project_id="proj-running",
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-running/retry-with-prompt",
        json={
            "system_prompt": "Test",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 400
    assert "completed, failed, or cancelled" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retry_with_prompt_requires_project(user_client, db):
    # Job without project should fail
    job = JobRecord(
        id="job-no-proj",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        project_id=None,
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-no-proj/retry-with-prompt",
        json={
            "system_prompt": "Test",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 400
    assert "must belong to a project" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retry_with_prompt_copies_job_fields(user_client, db):
    from app.db_models import Project

    project = Project(id="proj-copy", name="Copy Project", user_id="user-1")
    db.add(project)
    await db.flush()

    # Create job with various configs
    job = JobRecord(
        id="job-copy",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/watch?v=test",
        status="complete",
        title="Original",
        project_id="proj-copy",
        platforms="instagram,tiktok",
        mode="ai",
        caption_style='{"font": "Arial"}',
        audio_config='{"audio_track_id": "track-1"}',
        overlay_config='{"overlay_id": "overlay-1"}',
    )
    db.add(job)
    await db.commit()

    res = await user_client.post(
        "/api/jobs/job-copy/retry-with-prompt",
        json={
            "system_prompt": "New prompt",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    new_job_id = res.json()["job_id"]

    # Check new job has copied fields
    res = await user_client.get(f"/api/jobs/{new_job_id}")
    assert res.status_code == 200
    new_job = res.json()
    assert new_job["platforms"] == ["instagram", "tiktok"]
    assert new_job["mode"] == "ai"
    assert new_job["caption_style"]["font"] == "Arial"
    assert new_job["audio_config"]["audio_track_id"] == "track-1"
    assert new_job["overlay_config"]["overlay_id"] == "overlay-1"
    assert new_job["manual_segments"] is None  # Should NOT copy manual segments
