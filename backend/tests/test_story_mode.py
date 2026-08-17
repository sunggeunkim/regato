import json

import pytest

from app.db_models import JobRecord


@pytest.mark.asyncio
async def test_create_story_job(user_client):
    """Story mode job creation with default config."""
    res = await user_client.post("/api/projects", json={"name": "StoryTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"

    job_id = data["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    job = res.json()
    assert job["mode"] == "story"
    assert job["story_config"] is not None
    assert job["story_config"]["min_duration"] == 60
    assert job["story_config"]["max_duration"] == 180


@pytest.mark.asyncio
async def test_create_story_job_custom_duration(user_client):
    """Story mode with custom min/max in story_config."""
    res = await user_client.post("/api/projects", json={"name": "StoryTest2"})
    project_id = res.json()["id"]

    story_config = json.dumps({"min_duration": 90, "max_duration": 300})
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "story_config": story_config,
        },
    )
    assert res.status_code == 200

    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    job = res.json()
    assert job["story_config"]["min_duration"] == 90
    assert job["story_config"]["max_duration"] == 300


@pytest.mark.asyncio
async def test_story_config_invalid_json(user_client):
    """Bad JSON in story_config should return 400."""
    res = await user_client.post("/api/projects", json={"name": "StoryTest3"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "story_config": "not valid json",
        },
    )
    assert res.status_code == 400
    assert "story_config" in res.json()["detail"]


@pytest.mark.asyncio
async def test_story_config_min_gte_max(user_client):
    """story_config with min >= max should return 400."""
    res = await user_client.post("/api/projects", json={"name": "StoryTest4"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "story_config": json.dumps({"min_duration": 180, "max_duration": 60}),
        },
    )
    assert res.status_code == 400
    assert "min_duration" in res.json()["detail"]


@pytest.mark.asyncio
async def test_story_config_out_of_range(user_client):
    """story_config values outside bounds should return 400."""
    res = await user_client.post("/api/projects", json={"name": "StoryTest5"})
    project_id = res.json()["id"]

    # min_duration too low
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "story_config": json.dumps({"min_duration": 10, "max_duration": 180}),
        },
    )
    assert res.status_code == 400

    # max_duration too high
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "story_config": json.dumps({"min_duration": 60, "max_duration": 700}),
        },
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_title_prefix_stored(user_client):
    """Title prefix is saved on job."""
    res = await user_client.post("/api/projects", json={"name": "PrefixTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "ai",
            "title_prefix": "S1E5",
        },
    )
    assert res.status_code == 200

    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    job = res.json()
    assert job["title_prefix"] == "S1E5"


@pytest.mark.asyncio
async def test_title_prefix_applied(user_client):
    """Title prefix is prepended to explicit title."""
    res = await user_client.post("/api/projects", json={"name": "PrefixTest2"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "ai",
            "title": "My Video",
            "title_prefix": "S1E5",
        },
    )
    assert res.status_code == 200

    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    job = res.json()
    assert job["title"] == "S1E5 My Video"


@pytest.mark.asyncio
async def test_story_mode_with_prompt_version(user_client):
    """Story mode with custom system prompt creates a prompt version."""
    res = await user_client.post("/api/projects", json={"name": "StoryPromptTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "system_prompt": "Custom story prompt for testing",
            "min_clip_duration": "60",
            "max_clip_duration": "180",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    job = res.json()
    assert job["mode"] == "story"
    assert job["prompt_version"] is not None
    assert job["prompt_version"]["version"] == 1

    # Verify prompt version was created in the project. The submitted 60/180
    # is the story range, which lives in story_config; the prompt version's
    # range is the AI/scene one and stays at its default.
    res = await user_client.get(f"/api/projects/{project_id}/prompts")
    prompts = res.json()["prompts"]
    assert len(prompts) == 1
    assert prompts[0]["system_prompt"] == "Custom story prompt for testing"
    assert prompts[0]["min_clip_duration"] == 30
    assert prompts[0]["max_clip_duration"] == 60


@pytest.mark.asyncio
async def test_story_job_leaves_latest_prompt_durations_alone(user_client):
    """A story run must not change what the upload form pre-fills for AI mode.

    The form's AI-mode duration boxes come from /prompts/latest. A story job
    saving its 60-180 range there is how every project that ran a story ended
    up showing 60-180 as the AI default.
    """
    res = await user_client.post("/api/projects", json={"name": "StoryPrefill"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": project_id,
            "mode": "story",
            "system_prompt": "Story prompt",
            "min_clip_duration": "60",
            "max_clip_duration": "180",
            "story_config": json.dumps({"min_duration": 60, "max_duration": 180}),
        },
    )
    assert res.status_code == 200

    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    latest = res.json()
    assert latest["min_clip_duration"] == 30
    assert latest["max_clip_duration"] == 60


# --- StorySuggestion.transition is closed at the schema, not policed later ---
#
# StorySuggestion is the JSON schema the LLM's structured output is decoded
# against. When transition was a bare str, a real run filled it with a Korean
# narrative sentence, which sailed through analysis and killed the job at the
# render stage in merger.py - after every expensive stage had already run.


def _story_kwargs(**overrides):
    kwargs = dict(
        segments=[],
        title="t",
        description="d",
        narrative_arc="setup → payoff",
        virality_score=5,
        reasoning="r",
    )
    kwargs.update(overrides)
    return kwargs


def test_story_transition_rejects_free_text():
    from pydantic import ValidationError

    from app.models import StorySuggestion

    # The exact value from the production failure.
    with pytest.raises(ValidationError):
        StorySuggestion(
            **_story_kwargs(
                transition="이제 그 고백이 실제 삶으로 이어지는지 야고보의 관점에서 더 깊게 봅니다."
            )
        )


def test_story_transition_accepts_both_cut_styles():
    from app.models import StorySuggestion

    assert StorySuggestion(**_story_kwargs(transition="cut")).transition == "cut"
    assert StorySuggestion(**_story_kwargs()).transition == "crossfade"


def test_story_schema_constrains_transition_to_enum():
    """The constraint must live in the schema the LLM decodes against.

    Rejecting bad values after the fact would still fail the job; an enum in
    the schema means structured output cannot generate anything else.
    """
    from app.models import StoryAnalysisResponse

    schema = StoryAnalysisResponse.model_json_schema()
    transition = schema["$defs"]["StorySuggestion"]["properties"]["transition"]
    assert transition["enum"] == ["cut", "crossfade"]
