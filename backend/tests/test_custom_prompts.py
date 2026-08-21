"""Tests for custom LLM prompt support in the analyzer and job creation."""

from unittest.mock import MagicMock, patch

import pytest

from app.models import Transcript, TranscriptSegment, Word
from app.services.analyzer import _build_system_prompt, MAX_USER_PROMPT_LENGTH


def _make_transcript():
    """Create a minimal transcript for testing."""
    return Transcript(
        segments=[
            TranscriptSegment(
                start=0.0,
                end=5.0,
                text="Hello world this is a test",
                words=[
                    Word(start=0.0, end=1.0, text="Hello"),
                    Word(start=1.0, end=2.0, text="world"),
                    Word(start=2.0, end=3.0, text="this"),
                    Word(start=3.0, end=4.0, text="is"),
                    Word(start=4.0, end=5.0, text="a test"),
                ],
            )
        ],
        language="en",
        duration=5.0,
    )


def test_build_system_prompt_default():
    """Default system prompt should contain duration placeholders filled in."""
    result = _build_system_prompt(None, 15, 60)
    assert "15-60" in result


def test_build_system_prompt_custom():
    """Custom system prompt should have placeholders replaced."""
    result = _build_system_prompt(
        "Clips must be {min_duration}-{max_duration} seconds",
        20,
        45,
    )
    assert "20-45" in result


def test_max_user_prompt_length_constant():
    """Verify the max length constant is set."""
    assert MAX_USER_PROMPT_LENGTH == 2000


@patch("app.services.analyzer.OpenAI")
def test_analyze_with_user_prompt(mock_openai_cls):
    """User prompt should be appended to the user message content."""
    from app.services.analyzer import analyze_transcript

    # Mock the OpenAI response
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client

    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response

    transcript = _make_transcript()
    analyze_transcript(
        transcript,
        user_prompt="Focus on funny moments only",
        model="gpt-5.4-nano",
    )

    # Check that the user message includes the user_prompt
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    user_message = messages[1]["content"]
    assert "Additional instructions from the user:" in user_message
    assert "Focus on funny moments only" in user_message


@patch("app.services.analyzer.OpenAI")
def test_analyze_without_user_prompt(mock_openai_cls):
    """Without user prompt, the user message should just contain the transcript."""
    from app.services.analyzer import analyze_transcript

    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client

    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response

    transcript = _make_transcript()
    analyze_transcript(transcript, model="gpt-5.4-nano")

    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    user_message = messages[1]["content"]
    assert "Additional instructions from the user:" not in user_message
    assert "Here is the transcript:" in user_message


# --- Integration tests for job creation with user_prompt ---


@pytest.mark.asyncio
async def test_job_creation_with_user_prompt(user_client):
    """Job creation should accept and store user_prompt."""
    res = await user_client.post("/api/projects", json={"name": "UserPromptJob"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://www.youtube.com/watch?v=test123",
            "project_id": project_id,
            "system_prompt": "Custom system prompt",
            "user_prompt": "Pick clips about cooking tips",
            "min_clip_duration": 15,
            "max_clip_duration": 60,
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    # Verify user_prompt is stored in the job
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["user_prompt"] == "Pick clips about cooking tips"


@pytest.mark.asyncio
async def test_job_creation_without_user_prompt(user_client):
    """Job creation without user_prompt should have null user_prompt."""
    res = await user_client.post("/api/projects", json={"name": "NoUserPromptJob"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://www.youtube.com/watch?v=test456",
            "project_id": project_id,
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] is None


@pytest.mark.asyncio
async def test_job_user_prompt_length_validation(user_client):
    """User prompt exceeding 2000 chars should be rejected at job creation."""
    res = await user_client.post("/api/projects", json={"name": "LongPromptJob"})
    project_id = res.json()["id"]

    long_prompt = "x" * 2001
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://www.youtube.com/watch?v=test789",
            "project_id": project_id,
            "user_prompt": long_prompt,
        },
    )
    assert res.status_code == 400
    assert "2000" in res.json()["detail"]


@pytest.mark.asyncio
async def test_user_prompt_not_stored_in_manual_mode(user_client):
    """In manual mode, user_prompt should be ignored (null)."""
    res = await user_client.post("/api/projects", json={"name": "ManualMode"})
    project_id = res.json()["id"]

    import json

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://www.youtube.com/watch?v=manual1",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([{"start": 0, "end": 30}]),
            "user_prompt": "This should be ignored",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] is None


@pytest.mark.asyncio
async def test_user_prompt_stored_in_prompt_version_via_job(user_client):
    """When creating a job with system_prompt and user_prompt, both should be stored in prompt version."""
    res = await user_client.post("/api/projects", json={"name": "PVJob"})
    project_id = res.json()["id"]

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://www.youtube.com/watch?v=pv1",
            "project_id": project_id,
            "system_prompt": "My system prompt",
            "user_prompt": "My user instructions",
            "min_clip_duration": 10,
            "max_clip_duration": 40,
        },
    )
    assert res.status_code == 200

    # Check the prompt version was created with user_prompt
    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    assert res.status_code == 200
    data = res.json()
    assert data["system_prompt"] == "My system prompt"
    assert data["user_prompt"] == "My user instructions"
