"""Tests for scene detection service, scene analysis, and scene API endpoints."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.scene_detector import detect_scenes, extract_scene_thumbnail


def _make_mock_timecode(seconds: float):
    tc = MagicMock()
    tc.get_seconds.return_value = seconds
    return tc


@patch("app.services.scene_detector.detect")
def test_detect_scenes_adaptive_default(mock_detect, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = [
        (_make_mock_timecode(0.0), _make_mock_timecode(5.5)),
        (_make_mock_timecode(5.5), _make_mock_timecode(12.0)),
    ]
    result = detect_scenes(video)
    assert len(result) == 2
    assert result[0]["index"] == 0
    assert result[0]["start_time"] == 0.0
    assert result[0]["end_time"] == 5.5
    assert result[0]["duration"] == 5.5
    assert result[1]["index"] == 1
    call_args = mock_detect.call_args
    detector = call_args[0][1]
    assert type(detector).__name__ == "AdaptiveDetector"


@patch("app.services.scene_detector.detect")
def test_detect_scenes_content_method(mock_detect, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = [
        (_make_mock_timecode(0.0), _make_mock_timecode(10.0)),
    ]
    result = detect_scenes(video, method="content")
    assert len(result) == 1
    call_args = mock_detect.call_args
    detector = call_args[0][1]
    assert type(detector).__name__ == "ContentDetector"


@patch("app.services.scene_detector.detect")
def test_detect_scenes_custom_threshold(mock_detect, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = []
    detect_scenes(video, method="adaptive", threshold=5.0)
    call_args = mock_detect.call_args
    detector = call_args[0][1]
    assert detector.adaptive_threshold == 5.0


@patch("app.services.scene_detector.detect")
def test_detect_scenes_empty_video(mock_detect, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = []
    result = detect_scenes(video)
    assert result == []


def test_detect_scenes_file_not_found():
    with pytest.raises(FileNotFoundError, match="Source video not found"):
        detect_scenes(Path("/nonexistent/video.mp4"))


def test_detect_scenes_invalid_method(tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    with pytest.raises(ValueError, match="method must be 'adaptive' or 'content'"):
        detect_scenes(video, method="invalid")


@patch("app.services.scene_detector.detect")
def test_detect_scenes_rounds_timestamps(mock_detect, tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = [
        (_make_mock_timecode(1.23456789), _make_mock_timecode(4.98765432)),
    ]
    result = detect_scenes(video)
    assert result[0]["start_time"] == 1.235
    assert result[0]["end_time"] == 4.988
    assert result[0]["duration"] == 3.753


@patch("app.services.scene_detector.subprocess.run")
def test_extract_scene_thumbnail(mock_run, tmp_path):
    video = tmp_path / "video.mp4"
    output = tmp_path / "thumbs" / "scene_000.jpg"
    extract_scene_thumbnail(video, 5.0, output)
    mock_run.assert_called_once()
    args = mock_run.call_args[0][0]
    assert "ffmpeg" in args
    assert "-ss" in args
    assert "5.0" in args
    assert str(video) in args
    assert str(output) in args


@patch("app.services.scene_detector.subprocess.run")
def test_extract_scene_thumbnail_creates_parent_dir(mock_run, tmp_path):
    video = tmp_path / "video.mp4"
    output = tmp_path / "deep" / "nested" / "dir" / "thumb.jpg"
    extract_scene_thumbnail(video, 1.0, output)
    assert output.parent.exists()


def test_get_transcript_for_range_overlap():
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    transcript = Transcript(
        segments=[
            TranscriptSegment(start=0.0, end=5.0, text="Hello world",
                words=[Word(start=0.0, end=2.5, text="Hello"), Word(start=2.5, end=5.0, text="world")]),
            TranscriptSegment(start=5.0, end=10.0, text="Goodbye moon",
                words=[Word(start=5.0, end=7.5, text="Goodbye"), Word(start=7.5, end=10.0, text="moon")]),
            TranscriptSegment(start=10.0, end=15.0, text="See you soon",
                words=[Word(start=10.0, end=12.5, text="See you"), Word(start=12.5, end=15.0, text="soon")]),
        ],
        language="en", duration=15.0,
    )
    result = _get_transcript_for_range(transcript, 3.0, 8.0)
    assert "Hello world" in result
    assert "Goodbye moon" in result
    assert "See you soon" not in result


def test_get_transcript_for_range_no_overlap():
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    transcript = Transcript(
        segments=[TranscriptSegment(start=10.0, end=15.0, text="Late text",
            words=[Word(start=10.0, end=15.0, text="Late text")])],
        language="en", duration=15.0,
    )
    result = _get_transcript_for_range(transcript, 0.0, 5.0)
    assert result == ""


def test_get_transcript_for_range_truncation():
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    long_text = "A" * 250
    transcript = Transcript(
        segments=[TranscriptSegment(start=0.0, end=5.0, text=long_text,
            words=[Word(start=0.0, end=5.0, text=long_text)])],
        language="en", duration=5.0,
    )
    result = _get_transcript_for_range(transcript, 0.0, 5.0)
    assert len(result) == 200
    assert result.endswith("...")


def test_get_transcript_for_range_short_text():
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    transcript = Transcript(
        segments=[TranscriptSegment(start=0.0, end=5.0, text="Short",
            words=[Word(start=0.0, end=5.0, text="Short")])],
        language="en", duration=5.0,
    )
    result = _get_transcript_for_range(transcript, 0.0, 5.0)
    assert result == "Short"


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_basic(mock_openai_cls):
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    scenes = [
        {"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0},
        {"index": 1, "start_time": 10.0, "end_time": 20.0, "duration": 10.0},
    ]
    result = analyze_scenes(scenes)
    assert isinstance(result, list)
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    user_msg = messages[1]["content"]
    assert "2 detected scenes" in user_msg
    assert "Scene 1" in user_msg
    assert "Scene 2" in user_msg


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_with_transcript(mock_openai_cls):
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    transcript = Transcript(
        segments=[TranscriptSegment(start=0.0, end=10.0, text="First scene text",
            words=[Word(start=0.0, end=10.0, text="First scene text")])],
        language="en", duration=20.0,
    )
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    analyze_scenes(scenes, transcript=transcript)
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    user_msg = messages[1]["content"]
    assert "First scene text" in user_msg


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_with_user_prompt(mock_openai_cls):
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    analyze_scenes(scenes, user_prompt="Focus on action scenes")
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    user_msg = messages[1]["content"]
    assert "Additional instructions from the user:" in user_msg
    assert "Focus on action scenes" in user_msg


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_uses_scene_system_prompt(mock_openai_cls):
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    analyze_scenes(scenes)
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    system_msg = messages[0]["content"]
    assert "split into scenes" in system_msg


def test_scene_system_prompt_has_placeholders():
    from app.services.analyzer import SCENE_SYSTEM_PROMPT
    assert "{min_duration}" in SCENE_SYSTEM_PROMPT
    assert "{max_duration}" in SCENE_SYSTEM_PROMPT


def test_scene_system_prompt_builds_correctly():
    from app.services.analyzer import _build_system_prompt, SCENE_SYSTEM_PROMPT
    result = _build_system_prompt(SCENE_SYSTEM_PROMPT, 20, 90)
    assert "20-90" in result
    assert "{min_duration}" not in result


@pytest.mark.asyncio
async def test_scene_mode_job_creation(user_client):
    res = await user_client.post("/api/projects", json={"name": "SceneProject"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=scene1",
        "project_id": project_id, "mode": "scene"})
    assert res.status_code == 200
    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["mode"] == "scene"


@pytest.mark.asyncio
async def test_scene_mode_stores_user_prompt(user_client):
    res = await user_client.post("/api/projects", json={"name": "ScenePrompt"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=scene2",
        "project_id": project_id, "mode": "scene",
        "user_prompt": "Find action scenes"})
    assert res.status_code == 200
    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] == "Find action scenes"


@pytest.mark.asyncio
async def test_scene_mode_creates_prompt_version(user_client):
    res = await user_client.post("/api/projects", json={"name": "ScenePV"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=scene3",
        "project_id": project_id, "mode": "scene",
        "system_prompt": "Scene analysis prompt",
        "user_prompt": "Focus on transitions",
        "min_clip_duration": 10, "max_clip_duration": 45})
    assert res.status_code == 200
    res = await user_client.get(f"/api/projects/{project_id}/prompts/latest")
    assert res.status_code == 200
    data = res.json()
    assert data["system_prompt"] == "Scene analysis prompt"
    assert data["user_prompt"] == "Focus on transitions"


@pytest.mark.asyncio
async def test_invalid_mode_rejected(user_client):
    res = await user_client.post("/api/projects", json={"name": "InvalidMode"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=invalid",
        "project_id": project_id, "mode": "unknown"})
    assert res.status_code == 400
    assert "mode" in res.json()["detail"]


@pytest.mark.asyncio
async def test_get_scenes_no_data(user_client):
    res = await user_client.post("/api/projects", json={"name": "NoScenes"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=noscene",
        "project_id": project_id})
    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}/scenes")
    assert res.status_code == 404
    assert "Scene data not available" in res.json()["detail"]


@pytest.mark.asyncio
async def test_scene_count_in_job_response(user_client, db):
    """A job's page reports how many scenes it has, and the scenes themselves
    come from the picker's own endpoint."""
    import json
    res = await user_client.post("/api/projects", json={"name": "SceneData"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=scenedata",
        "project_id": project_id, "mode": "scene"})
    job_id = res.json()["job_id"]
    from app.job_repository import update_job as update_job_fn
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    await update_job_fn(db, job_id, scene_data=json.dumps(scenes))
    await db.commit()
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["scene_count"] == 1
    assert "scene_data" not in data

    res = await user_client.get(f"/api/jobs/{job_id}/scenes")
    assert res.status_code == 200
    assert res.json()["scenes"][0]["start_time"] == 0.0


@pytest.mark.asyncio
async def test_manual_mode_ignores_user_prompt(user_client):
    import json
    res = await user_client.post("/api/projects", json={"name": "ManualScene"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=manual_scene",
        "project_id": project_id, "mode": "manual",
        "manual_segments": json.dumps([{"start": 0, "end": 30}]),
        "user_prompt": "Should be ignored"})
    assert res.status_code == 200
    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["user_prompt"] is None


@pytest.mark.asyncio
async def test_detect_scenes_endpoint_invalid_method(user_client):
    res = await user_client.post("/api/projects", json={"name": "InvalidMethod"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=invalid_method",
        "project_id": project_id})
    job_id = res.json()["job_id"]
    res = await user_client.post(
        f"/api/jobs/{job_id}/detect-scenes", json={"method": "invalid"})
    assert res.status_code == 400
    assert "method" in res.json()["detail"]


@pytest.mark.asyncio
async def test_detect_scenes_endpoint_not_found(user_client):
    res = await user_client.post(
        "/api/jobs/nonexistent-id/detect-scenes", json={})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_get_scenes_endpoint_not_found(user_client):
    res = await user_client.get("/api/jobs/nonexistent-id/scenes")
    assert res.status_code == 404


@patch("app.services.scene_detector.detect")
def test_detect_scenes_content_custom_threshold(mock_detect, tmp_path):
    """Content method with custom threshold passes it through."""
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = []
    detect_scenes(video, method="content", threshold=35.0)
    call_args = mock_detect.call_args
    detector = call_args[0][1]
    assert type(detector).__name__ == "ContentDetector"
    assert detector._threshold == 35.0


@patch("app.services.scene_detector.detect")
def test_detect_scenes_min_scene_len_passed(mock_detect, tmp_path):
    """min_scene_len is passed to the detector."""
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = []
    detect_scenes(video, min_scene_len=30)
    call_args = mock_detect.call_args
    detector = call_args[0][1]
    assert detector.min_scene_len == 30


@patch("app.services.scene_detector.detect")
def test_detect_scenes_many_scenes(mock_detect, tmp_path):
    """Handle a larger number of detected scenes correctly."""
    video = tmp_path / "video.mp4"
    video.write_bytes(b"\x00")
    mock_detect.return_value = [
        (_make_mock_timecode(i * 5.0), _make_mock_timecode((i + 1) * 5.0))
        for i in range(20)
    ]
    result = detect_scenes(video)
    assert len(result) == 20
    for i, scene in enumerate(result):
        assert scene["index"] == i
        assert scene["duration"] == 5.0


@pytest.mark.asyncio
async def test_detect_scenes_endpoint_requires_auth(anon_client):
    """Anonymous users cannot call detect-scenes endpoint."""
    res = await anon_client.post("/api/jobs/some-id/detect-scenes", json={})
    assert res.status_code in (401, 403)


@pytest.mark.asyncio
async def test_get_scenes_endpoint_requires_auth(anon_client):
    """Anonymous users cannot call get scenes endpoint."""
    res = await anon_client.get("/api/jobs/some-id/scenes")
    assert res.status_code in (401, 403)


@pytest.mark.asyncio
async def test_scene_mode_default_params(user_client):
    """Scene mode job without optional params uses defaults."""
    res = await user_client.post("/api/projects", json={"name": "SceneDefaults"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=defaults",
        "project_id": project_id, "mode": "scene"})
    assert res.status_code == 200
    job_id = res.json()["job_id"]
    res = await user_client.get(f"/api/jobs/{job_id}")
    data = res.json()
    assert data["mode"] == "scene"
    assert data["user_prompt"] is None


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_custom_durations(mock_openai_cls):
    """Custom min/max durations are injected into the system prompt."""
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    analyze_scenes(scenes, min_clip_duration=20, max_clip_duration=90)
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    system_msg = messages[0]["content"]
    assert "20-90" in system_msg


@patch("app.services.analyzer.OpenAI")
def test_analyze_scenes_custom_system_prompt(mock_openai_cls):
    """Custom system prompt overrides the default SCENE_SYSTEM_PROMPT."""
    from app.services.analyzer import analyze_scenes
    mock_client = MagicMock()
    mock_openai_cls.return_value = mock_client
    mock_parsed = MagicMock()
    mock_parsed.clips = []
    mock_response = MagicMock()
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.parsed = mock_parsed
    mock_client.beta.chat.completions.parse.return_value = mock_response
    scenes = [{"index": 0, "start_time": 0.0, "end_time": 10.0, "duration": 10.0}]
    analyze_scenes(scenes, system_prompt="My custom prompt {min_duration}-{max_duration}")
    call_kwargs = mock_client.beta.chat.completions.parse.call_args
    messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
    system_msg = messages[0]["content"]
    assert "My custom prompt 15-60" in system_msg
    assert "split into scenes" not in system_msg


def test_get_transcript_for_range_exact_boundary():
    """Segment exactly at boundary is included."""
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    transcript = Transcript(
        segments=[
            TranscriptSegment(start=5.0, end=10.0, text="Boundary text",
                words=[Word(start=5.0, end=10.0, text="Boundary text")]),
        ],
        language="en", duration=10.0,
    )
    result = _get_transcript_for_range(transcript, 5.0, 10.0)
    assert "Boundary text" in result


def test_get_transcript_for_range_multiple_segments():
    """Multiple overlapping segments are joined with spaces."""
    from app.models import Transcript, TranscriptSegment, Word
    from app.services.analyzer import _get_transcript_for_range
    transcript = Transcript(
        segments=[
            TranscriptSegment(start=0.0, end=3.0, text="First",
                words=[Word(start=0.0, end=3.0, text="First")]),
            TranscriptSegment(start=3.0, end=6.0, text="Second",
                words=[Word(start=3.0, end=6.0, text="Second")]),
            TranscriptSegment(start=6.0, end=9.0, text="Third",
                words=[Word(start=6.0, end=9.0, text="Third")]),
        ],
        language="en", duration=9.0,
    )
    result = _get_transcript_for_range(transcript, 0.0, 9.0)
    assert result == "First Second Third"
