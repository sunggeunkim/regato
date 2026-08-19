"""Tests for the custom LLM prompt support feature.

Covers:
- user_prompt field in prompt versions (CRUD via API)
- user_prompt field in job creation and response
- user_prompt validation (length, manual mode exclusion)
- analyzer _build_system_prompt helper
- analyzer user_prompt integration
- pipeline user_prompt fallback logic (job-level vs prompt-version)
- PromptPreset DB model
"""

import pytest
from unittest.mock import MagicMock, patch

from app.db_models import Project, JobRecord, PromptVersion, PromptPreset
from app.services.analyzer import (
    _build_system_prompt,
    DEFAULT_SYSTEM_PROMPT,
    MAX_USER_PROMPT_LENGTH,
    analyze_transcript,
)
from app.models import Transcript, TranscriptSegment, Word


# ---------------------------------------------------------------------------
# Helper fixtures
# ---------------------------------------------------------------------------

def _make_transcript():
    """Create a minimal Transcript for testing."""
    return Transcript(
        segments=[
            TranscriptSegment(
                start=0.0,
                end=10.0,
                text="Hello world",
                words=[
                    Word(start=0.0, end=0.5, text="Hello"),
                    Word(start=0.5, end=1.0, text="world"),
                ],
            )
        ],
        language="en",
        duration=10.0,
    )


# ===========================================================================
# Unit tests: analyzer._build_system_prompt
# ===========================================================================

class TestBuildSystemPrompt:
    def test_default_prompt_with_durations(self):
        """Default prompt should inject min/max duration values."""
        result = _build_system_prompt(None, 15, 60)
        assert "15-60" in result
        assert "social media content strategist" in result

    def test_custom_template_with_format_placeholders(self):
        """Custom template with {min_duration} and {max_duration} placeholders."""
        template = "Make clips between {min_duration} and {max_duration} seconds."
        result = _build_system_prompt(template, 10, 45)
        assert result.startswith("Make clips between 10 and 45 seconds.")

    def test_custom_template_with_extra_braces(self):
        """Template with other braces should not crash, falls back to str.replace."""
        template = "Generate {style} clips, {min_duration}-{max_duration}s long."
        result = _build_system_prompt(template, 20, 50)
        assert "20" in result
        assert "50" in result

    def test_custom_template_no_placeholders(self):
        """Template without duration placeholders passes through unchanged,
        apart from the always-appended language rule."""
        template = "Just do your best."
        result = _build_system_prompt(template, 15, 60)
        assert result.startswith("Just do your best.")


# ===========================================================================
# Unit tests: analyzer.analyze_transcript with user_prompt
# ===========================================================================

class TestAnalyzeTranscriptUserPrompt:
    @patch("app.services.analyzer.OpenAI")
    def test_user_prompt_appended_to_user_content(self, mock_openai_cls):
        """When user_prompt is provided, it should be appended to the user message."""
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        # Set up mock response
        mock_parsed = MagicMock()
        mock_parsed.clips = []
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.parsed = mock_parsed
        mock_client.beta.chat.completions.parse.return_value = mock_response

        transcript = _make_transcript()
        analyze_transcript(
            transcript,
            user_prompt="Focus on humor and funny moments only",
        )

        # Verify the call was made
        call_args = mock_client.beta.chat.completions.parse.call_args
        messages = call_args.kwargs["messages"]
        user_message = messages[1]["content"]

        assert "Here is the transcript:" in user_message
        assert "Additional instructions from the user:" in user_message
        assert "Focus on humor and funny moments only" in user_message

    @patch("app.services.analyzer.OpenAI")
    def test_no_user_prompt_no_additional_instructions(self, mock_openai_cls):
        """When user_prompt is None, no additional instructions should be added."""
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        mock_parsed = MagicMock()
        mock_parsed.clips = []
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.parsed = mock_parsed
        mock_client.beta.chat.completions.parse.return_value = mock_response

        transcript = _make_transcript()
        analyze_transcript(transcript, user_prompt=None)

        call_args = mock_client.beta.chat.completions.parse.call_args
        messages = call_args.kwargs["messages"]
        user_message = messages[1]["content"]

        assert "Additional instructions from the user:" not in user_message

    @patch("app.services.analyzer.OpenAI")
    def test_empty_user_prompt_no_additional_instructions(self, mock_openai_cls):
        """When user_prompt is empty string, no additional instructions added."""
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        mock_parsed = MagicMock()
        mock_parsed.clips = []
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.parsed = mock_parsed
        mock_client.beta.chat.completions.parse.return_value = mock_response

        transcript = _make_transcript()
        analyze_transcript(transcript, user_prompt="")

        call_args = mock_client.beta.chat.completions.parse.call_args
        messages = call_args.kwargs["messages"]
        user_message = messages[1]["content"]

        assert "Additional instructions from the user:" not in user_message


# ===========================================================================
# API tests: prompt versions with user_prompt
# ===========================================================================

@pytest.mark.asyncio
async def test_create_prompt_with_user_prompt(user_client):
    """Creating a prompt version with user_prompt should persist and return it."""
    res = await user_client.post("/api/projects", json={"name": "UserPromptTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "Custom system prompt",
            "user_prompt": "Focus on educational content",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 1
    assert data["system_prompt"] == "Custom system prompt"
    assert data["user_prompt"] == "Focus on educational content"


@pytest.mark.asyncio
async def test_create_prompt_without_user_prompt(user_client):
    """Creating a prompt version without user_prompt should return None for it."""
    res = await user_client.post("/api/projects", json={"name": "NoUserPromptTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "Custom system prompt",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["user_prompt"] is None


@pytest.mark.asyncio
async def test_list_prompts_includes_user_prompt(user_client):
    """Listing prompt versions should include the user_prompt field."""
    res = await user_client.post("/api/projects", json={"name": "ListUserPromptTest"})
    project_id = res.json()["id"]

    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "SP1",
            "user_prompt": "UP1",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "SP2",
            "min_clip_duration": 15,
            "max_clip_duration": 45,
        },
    )

    res = await user_client.get(f"/api/projects/{project_id}/prompts")
    assert res.status_code == 200
    prompts = res.json()["prompts"]
    assert len(prompts) == 2
    # Newest first
    assert prompts[0]["user_prompt"] is None
    assert prompts[1]["user_prompt"] == "UP1"


@pytest.mark.asyncio
async def test_get_specific_prompt_version_includes_user_prompt(user_client):
    """Getting a specific prompt version by number should include user_prompt."""
    res = await user_client.post("/api/projects", json={"name": "SpecificPromptTest"})
    project_id = res.json()["id"]

    await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "SP",
            "user_prompt": "Find the funniest moments",
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )

    res = await user_client.get(f"/api/projects/{project_id}/prompts/1")
    assert res.status_code == 200
    assert res.json()["user_prompt"] == "Find the funniest moments"


@pytest.mark.asyncio
async def test_latest_prompt_default_includes_user_prompt_none(user_client):
    """Default latest prompt (no versions created) should have user_prompt: None."""
    res = await user_client.post("/api/projects", json={"name": "DefaultPromptTest"})
    project_id = res.json()["id"]

    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 0
    assert data["user_prompt"] is None


@pytest.mark.asyncio
async def test_prompt_user_prompt_too_long(user_client):
    """user_prompt exceeding 2000 characters should be rejected."""
    res = await user_client.post("/api/projects", json={"name": "LongPromptTest"})
    project_id = res.json()["id"]

    long_prompt = "x" * 2001
    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "System",
            "user_prompt": long_prompt,
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 422  # Pydantic validation error


@pytest.mark.asyncio
async def test_prompt_user_prompt_at_max_length(user_client):
    """user_prompt at exactly 2000 characters should be accepted."""
    res = await user_client.post("/api/projects", json={"name": "MaxLenPromptTest"})
    project_id = res.json()["id"]

    exact_prompt = "x" * 2000
    res = await user_client.post(
        f"/api/projects/{project_id}/prompts",
        json={
            "system_prompt": "System",
            "user_prompt": exact_prompt,
            "min_clip_duration": 10,
            "max_clip_duration": 30,
        },
    )
    assert res.status_code == 200
    assert res.json()["user_prompt"] == exact_prompt


# ===========================================================================
# API tests: job creation with user_prompt
# ===========================================================================

@pytest.mark.asyncio
async def test_job_creation_with_user_prompt(user_client, db):
    """Job creation with user_prompt should store it and include it in response."""
    # Create project
    res = await user_client.post("/api/projects", json={"name": "JobUserPromptTest"})
    project_id = res.json()["id"]

    # Create job with user_prompt (pipeline will fire in background and fail, which is fine)
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test123",
            "project_id": project_id,
            "user_prompt": "Only select clips with humor",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    # Verify job response includes user_prompt
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] == "Only select clips with humor"


@pytest.mark.asyncio
async def test_job_creation_without_user_prompt(user_client, db):
    """Job creation without user_prompt should have None in response."""
    res = await user_client.post("/api/projects", json={"name": "NoUPJobTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test456",
            "project_id": project_id,
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] is None


@pytest.mark.asyncio
async def test_job_user_prompt_too_long(user_client, db):
    """user_prompt exceeding 2000 chars in job creation should be rejected."""
    res = await user_client.post("/api/projects", json={"name": "LongUPJobTest"})
    project_id = res.json()["id"]

    long_prompt = "a" * 2001
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test789",
            "project_id": project_id,
            "user_prompt": long_prompt,
        },
    )
    assert res.status_code == 400
    assert "2000" in res.json()["detail"]


@pytest.mark.asyncio
async def test_job_user_prompt_at_max_length(user_client, db):
    """user_prompt at exactly 2000 chars should be accepted."""
    res = await user_client.post("/api/projects", json={"name": "MaxUPJobTest"})
    project_id = res.json()["id"]

    exact_prompt = "b" * 2000
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=testmax",
            "project_id": project_id,
            "user_prompt": exact_prompt,
        },
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_job_user_prompt_excluded_in_manual_mode(user_client, db):
    """In manual mode, user_prompt should not be stored on the job."""
    res = await user_client.post("/api/projects", json={"name": "ManualModeUPTest"})
    project_id = res.json()["id"]

    import json as json_mod
    manual_segments = json_mod.dumps([{"start": 0, "end": 15, "title": "Seg1"}])
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=manual",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": manual_segments,
            "user_prompt": "This should be ignored in manual mode",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] is None


@pytest.mark.asyncio
async def test_job_list_includes_user_prompt(user_client, db):
    """Job listing should include user_prompt in each job's data."""
    res = await user_client.post("/api/projects", json={"name": "ListJobUPTest"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=list1",
            "project_id": project_id,
            "user_prompt": "Find inspirational quotes",
        },
    )
    assert res.status_code == 200

    res = await user_client.get("/api/jobs")
    assert res.status_code == 200
    jobs = res.json()["jobs"]
    assert len(jobs) >= 1
    matching = [j for j in jobs if j["user_prompt"] == "Find inspirational quotes"]
    assert len(matching) == 1


# ===========================================================================
# DB model tests
# ===========================================================================

@pytest.mark.asyncio
async def test_prompt_preset_model(db):
    """PromptPreset model should be creatable and queryable."""
    preset = PromptPreset(
        name="Funny Clips",
        description="Find the funniest moments in the video",
        user_prompt="Focus on humor, comedy, and funny reactions. Avoid serious content.",
        is_global=True,
        user_id=None,
    )
    db.add(preset)
    await db.flush()

    assert preset.id is not None
    assert preset.name == "Funny Clips"
    assert preset.is_global is True
    assert preset.user_id is None


@pytest.mark.asyncio
async def test_prompt_preset_user_scoped(db, approved_user):
    """PromptPreset can be scoped to a specific user."""
    preset = PromptPreset(
        name="My Custom Preset",
        description="Personal preset",
        user_prompt="Only focus on tech topics",
        is_global=False,
        user_id=approved_user.id,
    )
    db.add(preset)
    await db.flush()

    assert preset.user_id == approved_user.id
    assert preset.is_global is False


@pytest.mark.asyncio
async def test_prompt_version_user_prompt_field(db, approved_user):
    """PromptVersion model should support the user_prompt field."""
    project = Project(id="pv-proj-1", user_id=approved_user.id, name="PV Test")
    db.add(project)
    await db.flush()

    pv = PromptVersion(
        project_id="pv-proj-1",
        user_id=approved_user.id,
        version=1,
        system_prompt="Test system prompt",
        user_prompt="Test user prompt",
        min_clip_duration=10,
        max_clip_duration=40,
    )
    db.add(pv)
    await db.flush()

    assert pv.user_prompt == "Test user prompt"


@pytest.mark.asyncio
async def test_prompt_version_user_prompt_nullable(db, approved_user):
    """PromptVersion user_prompt should be nullable."""
    project = Project(id="pv-proj-2", user_id=approved_user.id, name="PV Null Test")
    db.add(project)
    await db.flush()

    pv = PromptVersion(
        project_id="pv-proj-2",
        user_id=approved_user.id,
        version=1,
        system_prompt="Test system prompt",
        user_prompt=None,
        min_clip_duration=10,
        max_clip_duration=40,
    )
    db.add(pv)
    await db.flush()

    assert pv.user_prompt is None


@pytest.mark.asyncio
async def test_job_record_user_prompt_field(db, approved_user):
    """JobRecord model should support the user_prompt field."""
    project = Project(id="jr-proj-1", user_id=approved_user.id, name="JR Test")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id="jr-job-1",
        user_id=approved_user.id,
        project_id="jr-proj-1",
        source_type="youtube",
        status="queued",
        user_prompt="Custom instructions for this job",
    )
    db.add(job)
    await db.flush()

    assert job.user_prompt == "Custom instructions for this job"


# ===========================================================================
# Constants tests
# ===========================================================================

def test_max_user_prompt_length_constant():
    """MAX_USER_PROMPT_LENGTH should be 2000."""
    assert MAX_USER_PROMPT_LENGTH == 2000


# ===========================================================================
# Output language follows the transcript, whatever the prompt
# ===========================================================================

class TestTranscriptLanguageRule:
    """Every analyzer call must tell the model to answer in the transcript's
    language. Without it, a Korean video gets English clip titles and
    descriptions, because the instructions and schema are all in English and
    that is what the model defaults to.

    The rule is appended outside the editable template, because most projects
    carry a saved prompt version that is a frozen copy of an old default
    (prod job fbffa4b1: default-looking prompt, English titles on a Korean
    sermon). A rule that only lives in the default text never reaches them.
    """

    def test_appended_to_the_default_prompt(self):
        from app.services.analyzer import TRANSCRIPT_LANGUAGE_RULE

        assert _build_system_prompt(None, 30, 60).endswith(TRANSCRIPT_LANGUAGE_RULE)

    def test_appended_to_saved_custom_prompts_too(self):
        """A frozen copy of the old default is the case that motivated this.
        DEFAULT_SYSTEM_PROMPT passed as an explicit template is exactly what
        such a saved prompt version holds."""
        from app.services.analyzer import TRANSCRIPT_LANGUAGE_RULE

        for template in (DEFAULT_SYSTEM_PROMPT, "Find the funniest moments."):
            built = _build_system_prompt(template, 30, 60)
            assert built.endswith(TRANSCRIPT_LANGUAGE_RULE)

    def test_rule_comes_after_the_custom_text(self):
        """The rule yields to explicit instructions, so it must sit below
        them - it reads "unless the instructions above say otherwise"."""
        from app.services.analyzer import TRANSCRIPT_LANGUAGE_RULE

        built = _build_system_prompt("Always write titles in English.", 30, 60)
        assert built.index("Always write titles in English.") < built.index(
            TRANSCRIPT_LANGUAGE_RULE
        )

    def test_every_analyze_entry_point_sends_the_rule(self):
        """analyze_transcript, analyze_scenes and analyze_story must all put
        the rule in the system message they send."""
        from unittest.mock import MagicMock, patch
        from app.services.analyzer import (
            TRANSCRIPT_LANGUAGE_RULE,
            analyze_scenes,
            analyze_story,
        )

        transcript = _make_transcript()
        scenes = [{"index": 0, "start_time": 0.0, "end_time": 30.0, "duration": 30.0}]

        with patch("app.services.analyzer.OpenAI") as mock_openai_cls:
            mock_client = MagicMock()
            mock_openai_cls.return_value = mock_client
            mock_parsed = MagicMock()
            mock_parsed.clips = []
            mock_parsed.stories = []
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.parsed = mock_parsed
            mock_client.beta.chat.completions.parse.return_value = mock_response

            analyze_transcript(transcript)
            analyze_scenes(scenes, transcript)
            analyze_story(transcript)

            calls = mock_client.beta.chat.completions.parse.call_args_list
            assert len(calls) == 3
            for call in calls:
                system_message = call.kwargs["messages"][0]
                assert system_message["role"] == "system"
                assert TRANSCRIPT_LANGUAGE_RULE in system_message["content"]
