import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project


# ---------- Helpers ----------

async def _setup_job_with_clip(
    db,
    project_id="ce-proj",
    job_id="ce-job",
    clip_id="ce-clip",
    user_id="user-1",
    clip_start=10.0,
    clip_end=40.0,
    platforms="instagram,youtube",
    extra_clips=None,
):
    """Create a project, job, and clip with optional export records."""
    project = Project(id=project_id, user_id=user_id, name="Clip Edit Test")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type="upload",
        status="complete",
        platforms=platforms,
    )
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        id=clip_id,
        job_id=job_id,
        index=0,
        title="Test Clip",
        description="Test description",
        start_time=clip_start,
        end_time=clip_end,
        duration=clip_end - clip_start,
        virality_score=7,
        reasoning="Good content",
    )
    db.add(clip)
    await db.flush()

    # Add export records
    for platform in platforms.split(","):
        export = ClipExportRecord(
            clip_id=clip_id,
            platform=platform,
            filename=f"clip_001_{platform}.mp4",
            file_size_bytes=1000,
            download_url=f"/api/clips/{job_id}/clip_001_{platform}.mp4",
        )
        db.add(export)

    if extra_clips:
        for ec in extra_clips:
            db.add(ClipRecord(job_id=job_id, **ec))

    await db.commit()
    return job, clip


def _make_source_video(job_id, tmp_path=None):
    """Create a dummy source video file."""
    from app.config import settings
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)
    source = job_dir / "source.mp4"
    source.write_bytes(b"fake-video-data")
    return source


def _make_transcript(job_id):
    """Create a dummy transcript file with words spanning 0-60s."""
    from app.config import settings
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    transcript_data = {
        "segments": [
            {
                "start": 0.0,
                "end": 30.0,
                "text": "Hello world this is a test",
                "words": [
                    {"text": "Hello", "start": 5.0, "end": 6.0},
                    {"text": "world", "start": 6.0, "end": 7.0},
                    {"text": "this", "start": 15.0, "end": 16.0},
                    {"text": "is", "start": 16.0, "end": 17.0},
                    {"text": "a", "start": 25.0, "end": 26.0},
                    {"text": "test", "start": 26.0, "end": 27.0},
                ],
            },
            {
                "start": 30.0,
                "end": 60.0,
                "text": "More words here",
                "words": [
                    {"text": "More", "start": 30.0, "end": 31.0},
                    {"text": "words", "start": 35.0, "end": 36.0},
                    {"text": "here", "start": 45.0, "end": 46.0},
                ],
            },
        ]
    }
    transcript_path.write_text(json.dumps(transcript_data))
    return transcript_path


# Mock all ffmpeg-dependent services to avoid needing real ffmpeg
def _mock_extract_clip(source, start, end, output, padding=0.5):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"extracted-clip-data")
    return output


def _mock_crop_to_vertical(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"cropped-clip-data")
    return output_path


def _mock_burn_captions(video_path, words, output_path, caption_style=None):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"captioned-clip-data")
    return output_path


def _mock_export_for_platform(input_path, platform, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"exported-clip-data")
    return output_path


def _mock_extract_frame(source_path, t, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"frame-jpeg-data")


# Patches for all pipeline services
_service_patches = {
    "app.routes.clips.extractor.extract_clip": _mock_extract_clip,
    "app.routes.clips.cropper.crop_to_vertical": _mock_crop_to_vertical,
    "app.routes.clips.captioner.burn_captions": _mock_burn_captions,
    "app.routes.clips.exporter.export_for_platform": _mock_export_for_platform,
    "app.routes.clips.r2_upload": lambda *a, **kw: None,
    "app.routes.clips.r2_download_if_missing": lambda *a, **kw: None,
    "app.routes.clips.r2_presigned_url": lambda *a, **kw: None,
}


def _apply_patches():
    """Return a list of started patch context managers."""
    patchers = []
    for target, replacement in _service_patches.items():
        p = patch(target, side_effect=replacement)
        p.start()
        patchers.append(p)
    return patchers


def _stop_patches(patchers):
    for p in patchers:
        p.stop()


# ==================== METADATA UPDATE TESTS ====================

@pytest.mark.asyncio
async def test_update_clip_title(user_client, db):
    await _setup_job_with_clip(db, project_id="up-proj-1", job_id="up-job-1", clip_id="up-clip-1")
    res = await user_client.patch("/api/clips/up-clip-1", json={"title": "New Title", "description": "Updated"})
    assert res.status_code == 200
    assert res.json()["title"] == "New Title"
    assert res.json()["description"] == "Updated"


@pytest.mark.asyncio
async def test_clip_not_found(user_client):
    res = await user_client.patch("/api/clips/nonexistent", json={"title": "X"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_clip_edit_requires_auth(anon_client):
    res = await anon_client.patch("/api/clips/any", json={"title": "X"})
    assert res.status_code == 401


# ==================== ENHANCED TRIM TESTS ====================

@pytest.mark.asyncio
async def test_trim_clip_full_reprocessing(user_client, db):
    """Trim should re-extract, re-crop, re-caption, and re-export."""
    await _setup_job_with_clip(db, project_id="tr-proj-1", job_id="tr-job-1", clip_id="tr-clip-1")
    _make_source_video("tr-job-1")
    _make_transcript("tr-job-1")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/tr-clip-1/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "trimmed"
        assert data["start_time"] == 15.0
        assert data["end_time"] == 35.0
        assert data["duration"] == 20.0
        assert data["id"] == "tr-clip-1"
        assert len(data["exports"]) == 2  # instagram, youtube
        platforms = {e["platform"] for e in data["exports"]}
        assert platforms == {"instagram", "youtube"}
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_trim_clip_missing_params(user_client, db):
    """Trim requires start_time and end_time."""
    await _setup_job_with_clip(db, project_id="tr-proj-2", job_id="tr-job-2", clip_id="tr-clip-2")
    res = await user_client.post("/api/clips/tr-clip-2/trim", json={"start_time": 5})
    assert res.status_code == 400
    assert "end_time" in res.json()["detail"]


@pytest.mark.asyncio
async def test_trim_clip_end_before_start(user_client, db):
    """end_time must be > start_time."""
    await _setup_job_with_clip(db, project_id="tr-proj-3", job_id="tr-job-3", clip_id="tr-clip-3")
    res = await user_client.post(
        "/api/clips/tr-clip-3/trim",
        json={"start_time": 25, "end_time": 5},
    )
    assert res.status_code == 400
    assert "greater" in res.json()["detail"]


@pytest.mark.asyncio
async def test_trim_clip_min_duration(user_client, db):
    """Minimum clip duration is 1 second."""
    await _setup_job_with_clip(db, project_id="tr-proj-4", job_id="tr-job-4", clip_id="tr-clip-4")
    res = await user_client.post(
        "/api/clips/tr-clip-4/trim",
        json={"start_time": 10, "end_time": 10.5},
    )
    assert res.status_code == 400
    assert "1 second" in res.json()["detail"]


@pytest.mark.asyncio
async def test_trim_clip_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/trim", json={"start_time": 5, "end_time": 25})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_trim_clip_no_source_video(user_client, db):
    """Trim fails if source video is missing."""
    await _setup_job_with_clip(db, project_id="tr-proj-5", job_id="tr-job-5", clip_id="tr-clip-5")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/tr-clip-5/trim",
            json={"start_time": 5, "end_time": 25},
        )
        assert res.status_code == 400
        assert "Source video" in res.json()["detail"]
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_trim_clip_without_transcript(user_client, db):
    """Trim should succeed even without a transcript (empty words)."""
    await _setup_job_with_clip(db, project_id="tr-proj-6", job_id="tr-job-6", clip_id="tr-clip-6")
    _make_source_video("tr-job-6")
    # No transcript file created
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/tr-clip-6/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "trimmed"
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_trim_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/trim", json={"start_time": 5, "end_time": 25})
    assert res.status_code == 401


# ==================== SPLIT TESTS ====================

@pytest.mark.asyncio
async def test_split_clip_success(user_client, db):
    """Split a clip into two halves at the split_time."""
    await _setup_job_with_clip(
        db, project_id="sp-proj-1", job_id="sp-job-1", clip_id="sp-clip-1",
        clip_start=10.0, clip_end=40.0,
    )
    _make_source_video("sp-job-1")
    _make_transcript("sp-job-1")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sp-clip-1/split",
            json={"split_time": 25.0},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "split"
        assert len(data["clips"]) == 2

        # First half: original clip updated
        clip1 = data["clips"][0]
        assert clip1["id"] == "sp-clip-1"
        assert clip1["start_time"] == 10.0
        assert clip1["end_time"] == 25.0
        assert clip1["duration"] == 15.0

        # Second half: new clip created
        clip2 = data["clips"][1]
        assert clip2["id"] != "sp-clip-1"  # new clip id
        assert clip2["start_time"] == 25.0
        assert clip2["end_time"] == 40.0
        assert clip2["duration"] == 15.0

        # Both should have exports
        assert len(clip1["exports"]) == 2
        assert len(clip2["exports"]) == 2
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_split_clip_missing_split_time(user_client, db):
    await _setup_job_with_clip(db, project_id="sp-proj-2", job_id="sp-job-2", clip_id="sp-clip-2")
    res = await user_client.post("/api/clips/sp-clip-2/split", json={})
    assert res.status_code == 400
    assert "split_time" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_too_close_to_start(user_client, db):
    """split_time must be > 0.5s after clip start."""
    await _setup_job_with_clip(
        db, project_id="sp-proj-3", job_id="sp-job-3", clip_id="sp-clip-3",
        clip_start=10.0, clip_end=40.0,
    )
    res = await user_client.post(
        "/api/clips/sp-clip-3/split",
        json={"split_time": 10.3},
    )
    assert res.status_code == 400
    assert "after clip start" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_too_close_to_end(user_client, db):
    """split_time must be > 0.5s before clip end."""
    await _setup_job_with_clip(
        db, project_id="sp-proj-4", job_id="sp-job-4", clip_id="sp-clip-4",
        clip_start=10.0, clip_end=40.0,
    )
    res = await user_client.post(
        "/api/clips/sp-clip-4/split",
        json={"split_time": 39.8},
    )
    assert res.status_code == 400
    assert "before clip end" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/split", json={"split_time": 20})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_split_clip_no_source_video(user_client, db):
    await _setup_job_with_clip(db, project_id="sp-proj-5", job_id="sp-job-5", clip_id="sp-clip-5")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sp-clip-5/split",
            json={"split_time": 25},
        )
        assert res.status_code == 400
        assert "Source video" in res.json()["detail"]
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_split_new_clip_index(user_client, db):
    """New clip from split should have index = max existing + 1."""
    extra_clips = [
        {
            "id": "sp-clip-6b",
            "index": 1,
            "title": "Another clip",
            "start_time": 50.0,
            "end_time": 70.0,
            "duration": 20.0,
            "virality_score": 5,
        },
    ]
    await _setup_job_with_clip(
        db, project_id="sp-proj-6", job_id="sp-job-6", clip_id="sp-clip-6",
        clip_start=10.0, clip_end=40.0,
        extra_clips=extra_clips,
    )
    _make_source_video("sp-job-6")
    _make_transcript("sp-job-6")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sp-clip-6/split",
            json={"split_time": 25.0},
        )
        assert res.status_code == 200
        data = res.json()
        # max existing index is 1, so new clip index should be 2
        new_clip = data["clips"][1]
        assert new_clip["index"] == 2
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_split_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/split", json={"split_time": 20})
    assert res.status_code == 401


# ==================== SOURCE VIDEO TESTS ====================

@pytest.mark.asyncio
async def test_source_video_success(user_client, db):
    """Source video should be served when it exists locally."""
    await _setup_job_with_clip(db, project_id="sv-proj-1", job_id="sv-job-1", clip_id="sv-clip-1")
    _make_source_video("sv-job-1")
    patchers = _apply_patches()
    try:
        res = await user_client.get("/api/jobs/sv-job-1/source-video")
        assert res.status_code == 200
        assert res.headers["content-type"] == "video/mp4"
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_source_video_not_found(user_client, db):
    await _setup_job_with_clip(db, project_id="sv-proj-2", job_id="sv-job-2", clip_id="sv-clip-2")
    patchers = _apply_patches()
    try:
        res = await user_client.get("/api/jobs/sv-job-2/source-video")
        assert res.status_code == 404
        assert "Source video" in res.json()["detail"]
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_source_video_job_not_found(user_client):
    res = await user_client.get("/api/jobs/nonexistent/source-video")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_source_video_requires_auth(anon_client):
    res = await anon_client.get("/api/jobs/any-job/source-video")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_source_video_r2_redirect(user_client, db):
    """When R2 presigned URL is available, should redirect."""
    await _setup_job_with_clip(db, project_id="sv-proj-3", job_id="sv-job-3", clip_id="sv-clip-3")
    with patch("app.routes.clips.r2_presigned_url", return_value="https://r2.example.com/video.mp4"), \
         patch("app.routes.clips.r2_download_if_missing"):
        res = await user_client.get("/api/jobs/sv-job-3/source-video", follow_redirects=False)
        assert res.status_code == 307
        assert "r2.example.com" in res.headers["location"]


# ==================== FRAME EXTRACTION TESTS ====================

@pytest.mark.asyncio
async def test_get_frame_success(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-1", job_id="fr-job-1", clip_id="fr-clip-1")
    _make_source_video("fr-job-1")
    with patch("app.routes.clips.r2_download_if_missing"), \
         patch("app.routes.clips._extract_frame", side_effect=_mock_extract_frame):
        res = await user_client.get("/api/jobs/fr-job-1/frame?t=5.0")
        assert res.status_code == 200
        assert res.headers["content-type"] == "image/jpeg"


@pytest.mark.asyncio
async def test_get_frame_negative_time(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-2", job_id="fr-job-2", clip_id="fr-clip-2")
    _make_source_video("fr-job-2")
    with patch("app.routes.clips.r2_download_if_missing"):
        res = await user_client.get("/api/jobs/fr-job-2/frame?t=-1")
        assert res.status_code == 400
        assert "non-negative" in res.json()["detail"]


@pytest.mark.asyncio
async def test_get_frame_no_source(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-3", job_id="fr-job-3", clip_id="fr-clip-3")
    with patch("app.routes.clips.r2_download_if_missing"):
        res = await user_client.get("/api/jobs/fr-job-3/frame?t=5.0")
        assert res.status_code == 404
        assert "Source video" in res.json()["detail"]


@pytest.mark.asyncio
async def test_get_frame_requires_auth(anon_client):
    res = await anon_client.get("/api/jobs/any-job/frame?t=5")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_get_frame_job_not_found(user_client):
    res = await user_client.get("/api/jobs/nonexistent/frame?t=5")
    assert res.status_code == 404
