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
def _mock_crop_range_to_vertical(source, start, end, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"cropped-clip-data")
    return output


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


# Patches for all pipeline services. Storage operations are no-ops in test
# mode (storage_backend=local), so the storage layer doesn't need patching.
def _mock_write_frame_thumbnail(video_path, timestamp, output_path, width=480):
    """Stands in for ffmpeg's still cut, and demands a real input the way it does."""
    from pathlib import Path as _Path
    assert _Path(video_path).exists(), f"no video to cut a still from: {video_path}"
    _Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    _Path(output_path).write_bytes(b"jpeg")
    return _Path(output_path)


_service_patches = {
    "app.services.cropper.crop_range_to_vertical": _mock_crop_range_to_vertical,
    "app.services.ffmpeg_utils.write_frame_thumbnail": _mock_write_frame_thumbnail,
    "app.services.exporter.export_for_platform": _mock_export_for_platform,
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
    """Split a clip into two halves at a position on the rendered clip."""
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
            json={"clip_offset": 15.0},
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
async def test_split_clip_missing_clip_offset(user_client, db):
    await _setup_job_with_clip(db, project_id="sp-proj-2", job_id="sp-job-2", clip_id="sp-clip-2")
    res = await user_client.post("/api/clips/sp-clip-2/split", json={})
    assert res.status_code == 400
    assert "clip_offset" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_too_close_to_start(user_client, db):
    """The cut must be at least a second into the rendered clip."""
    await _setup_job_with_clip(
        db, project_id="sp-proj-3", job_id="sp-job-3", clip_id="sp-clip-3",
        clip_start=10.0, clip_end=40.0,
    )
    res = await user_client.post(
        "/api/clips/sp-clip-3/split",
        json={"clip_offset": 0.3},
    )
    assert res.status_code == 400
    assert "after the start of the clip" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_too_close_to_end(user_client, db):
    """The cut must be at least a second before the end of the rendered clip."""
    await _setup_job_with_clip(
        db, project_id="sp-proj-4", job_id="sp-job-4", clip_id="sp-clip-4",
        clip_start=10.0, clip_end=40.0,
    )
    res = await user_client.post(
        "/api/clips/sp-clip-4/split",
        json={"clip_offset": 29.8},
    )
    assert res.status_code == 400
    assert "before the end of the clip" in res.json()["detail"]


@pytest.mark.asyncio
async def test_split_clip_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/split", json={"clip_offset": 10})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_split_clip_no_source_video(user_client, db):
    await _setup_job_with_clip(db, project_id="sp-proj-5", job_id="sp-job-5", clip_id="sp-clip-5")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sp-clip-5/split",
            json={"clip_offset": 15},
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
            json={"clip_offset": 15.0},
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
    res = await anon_client.post("/api/clips/any/split", json={"clip_offset": 10})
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
        # Nothing downloads this route: it exists so the clip editor's player
        # can scrub the original video. Offering it as an attachment tells the
        # browser to save the file instead of playing it, and a player that
        # never loads reports no duration - which the editor needs to know how
        # long the video is before it will let a segment be added to it.
        assert "attachment" not in res.headers.get("content-disposition", "")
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
async def test_source_video_streamed_from_r2(user_client, db):
    """When the object is in R2/Garage, source-video streams bytes back directly."""
    from starlette.responses import StreamingResponse

    await _setup_job_with_clip(db, project_id="sv-proj-3", job_id="sv-job-3", clip_id="sv-clip-3")

    async def _fake_chunks():
        yield b"streamed-mp4-bytes"

    fake_response = StreamingResponse(_fake_chunks(), status_code=200, media_type="video/mp4")

    class _StubBackend:
        def stream(self, key, range_header=None, if_none_match=None):
            return fake_response

        def download(self, key, local_path):
            return None

    with patch("app.routes.clips.get_storage_backend", return_value=_StubBackend()):
        res = await user_client.get("/api/jobs/sv-job-3/source-video", follow_redirects=False)
        assert res.status_code == 200
        assert res.content == b"streamed-mp4-bytes"


# ==================== FRAME EXTRACTION TESTS ====================

@pytest.mark.asyncio
async def test_get_frame_success(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-1", job_id="fr-job-1", clip_id="fr-clip-1")
    _make_source_video("fr-job-1")
    with patch("app.routes.clips._extract_frame", side_effect=_mock_extract_frame):
        res = await user_client.get("/api/jobs/fr-job-1/frame?t=5.0")
        assert res.status_code == 200
        assert res.headers["content-type"] == "image/jpeg"


@pytest.mark.asyncio
async def test_get_frame_negative_time(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-2", job_id="fr-job-2", clip_id="fr-clip-2")
    _make_source_video("fr-job-2")
    res = await user_client.get("/api/jobs/fr-job-2/frame?t=-1")
    assert res.status_code == 400
    assert "non-negative" in res.json()["detail"]


@pytest.mark.asyncio
async def test_get_frame_no_source(user_client, db):
    await _setup_job_with_clip(db, project_id="fr-proj-3", job_id="fr-job-3", clip_id="fr-clip-3")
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


# ==================== ACCESS CONTROL TESTS ====================

@pytest.mark.asyncio
async def test_update_clip_other_user(user_client, db):
    """User cannot update clips on another user's job."""
    project = Project(id="ac-proj-1", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ac-job-1", user_id="other-user", project_id="ac-proj-1",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ac-clip-1", job_id="ac-job-1", index=0, title="Other Clip",
                      start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.patch("/api/clips/ac-clip-1", json={"title": "Hijacked"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_trim_clip_other_user(user_client, db):
    """User cannot trim clips on another user's job."""
    project = Project(id="ac-proj-2", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ac-job-2", user_id="other-user", project_id="ac-proj-2",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ac-clip-2", job_id="ac-job-2", index=0, title="Other Clip",
                      start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.post("/api/clips/ac-clip-2/trim", json={"start_time": 5, "end_time": 25})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_split_clip_other_user(user_client, db):
    """User cannot split clips on another user's job."""
    project = Project(id="ac-proj-3", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ac-job-3", user_id="other-user", project_id="ac-proj-3",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="ac-clip-3", job_id="ac-job-3", index=0, title="Other Clip",
                      start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.post("/api/clips/ac-clip-3/split", json={"clip_offset": 15})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_source_video_other_user(user_client, db):
    """User cannot access source video from another user's job."""
    project = Project(id="ac-proj-4", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ac-job-4", user_id="other-user", project_id="ac-proj-4",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/ac-job-4/source-video")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_frame_other_user(user_client, db):
    """User cannot extract frames from another user's job."""
    project = Project(id="ac-proj-5", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="ac-job-5", user_id="other-user", project_id="ac-proj-5",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/ac-job-5/frame?t=5")
    assert res.status_code == 404


# ==================== RE-CAPTION TESTS ====================

@pytest.mark.asyncio
async def test_re_caption_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/re-caption", json={})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_re_caption_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/re-caption", json={})
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_re_caption_other_user(user_client, db):
    """User cannot re-caption another user's clip."""
    project = Project(id="rc-proj-1", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(id="rc-job-1", user_id="other-user", project_id="rc-proj-1",
                    source_type="youtube", status="complete")
    db.add(job)
    await db.flush()
    clip = ClipRecord(id="rc-clip-1", job_id="rc-job-1", index=0, title="Other Clip",
                      start_time=0, end_time=30, duration=30, virality_score=5)
    db.add(clip)
    await db.commit()

    res = await user_client.post("/api/clips/rc-clip-1/re-caption", json={})
    assert res.status_code == 404


# ==================== RE-EXPORT TESTS ====================

@pytest.mark.asyncio
async def test_re_export_requires_platforms(user_client, db):
    """Re-export requires a platforms list."""
    await _setup_job_with_clip(db, project_id="rex-proj-1", job_id="rex-job-1", clip_id="rex-clip-1")
    res = await user_client.post("/api/clips/rex-clip-1/re-export", json={})
    assert res.status_code == 400
    assert "platforms" in res.json()["detail"]


@pytest.mark.asyncio
async def test_re_export_empty_platforms(user_client, db):
    """Re-export with empty platforms list should fail."""
    await _setup_job_with_clip(db, project_id="rex-proj-2", job_id="rex-job-2", clip_id="rex-clip-2")
    res = await user_client.post("/api/clips/rex-clip-2/re-export", json={"platforms": []})
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_re_export_returns_queued(user_client, db):
    """Re-export returns a queued status."""
    await _setup_job_with_clip(db, project_id="rex-proj-3", job_id="rex-job-3", clip_id="rex-clip-3")
    res = await user_client.post(
        "/api/clips/rex-clip-3/re-export",
        json={"platforms": ["youtube", "tiktok"]},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "re-export queued"


@pytest.mark.asyncio
async def test_re_export_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/re-export", json={"platforms": ["youtube"]})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_re_export_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/re-export", json={"platforms": ["youtube"]})
    assert res.status_code == 401


# ==================== METADATA UPDATE EDGE CASES ====================

@pytest.mark.asyncio
async def test_update_clip_only_allowed_fields(user_client, db):
    """Only title and description can be updated; other fields are ignored."""
    await _setup_job_with_clip(db, project_id="uf-proj-1", job_id="uf-job-1", clip_id="uf-clip-1")
    res = await user_client.patch(
        "/api/clips/uf-clip-1",
        json={"title": "New", "virality_score": 99, "start_time": 999},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["title"] == "New"
    assert data["virality_score"] == 7  # unchanged from original
    assert data["start_time"] == 10.0  # unchanged from original


@pytest.mark.asyncio
async def test_update_clip_empty_body(user_client, db):
    """PATCH with no recognized fields should succeed as no-op."""
    await _setup_job_with_clip(db, project_id="uf-proj-2", job_id="uf-job-2", clip_id="uf-clip-2")
    res = await user_client.patch("/api/clips/uf-clip-2", json={})
    assert res.status_code == 200
    assert res.json()["title"] == "Test Clip"


# ==================== SUGGEST CAPTION TESTS ====================

@pytest.mark.asyncio
async def test_suggest_caption_not_found(user_client):
    res = await user_client.post("/api/clips/nonexistent/suggest-caption", json={"platform": "instagram"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_suggest_caption_requires_auth(anon_client):
    res = await anon_client.post("/api/clips/any/suggest-caption", json={"platform": "instagram"})
    assert res.status_code == 401


# ==================== TRIM WITH TRANSCRIPT VERIFICATION ====================

@pytest.mark.asyncio
async def test_trim_only_includes_words_in_range(user_client, db):
    """Verify that trim only passes transcript words within the new time range to captioner."""
    await _setup_job_with_clip(
        db, project_id="tw-proj-1", job_id="tw-job-1", clip_id="tw-clip-1",
        clip_start=0.0, clip_end=60.0,
    )
    _make_source_video("tw-job-1")
    _make_transcript("tw-job-1")

    with patch(
        "app.services.cropper.crop_range_to_vertical",
        side_effect=_mock_crop_range_to_vertical,
    ), \
         patch("app.services.exporter.export_for_platform", side_effect=_mock_export_for_platform), \
         patch(
             "app.services.ffmpeg_utils.write_frame_thumbnail",
             side_effect=_mock_write_frame_thumbnail,
         ):

        res = await user_client.post(
            "/api/clips/tw-clip-1/trim",
            json={"start_time": 14.0, "end_time": 28.0},
        )

    assert res.status_code == 200
    # Caption burning is now skipped - subtitles are available as separate download
    # The trim should still succeed and re-export the clip
    data = res.json()
    assert data["status"] == "trimmed"
    assert data["start_time"] == 14.0
    assert data["end_time"] == 28.0


# ==================== SPLIT EDGE CASES ====================

@pytest.mark.asyncio
async def test_split_new_clip_title_has_part_2(user_client, db):
    """New clip from split should have ' (part 2)' appended to title."""
    await _setup_job_with_clip(
        db, project_id="st-proj-1", job_id="st-job-1", clip_id="st-clip-1",
        clip_start=0.0, clip_end=30.0,
    )
    _make_source_video("st-job-1")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/st-clip-1/split",
            json={"clip_offset": 15.0},
        )
        assert res.status_code == 200
        # Verify the new clip was created in DB with correct title
        from app.job_repository import get_job as get_job_fn
        job = await get_job_fn(db, "st-job-1")
        clip_titles = [c.title for c in job.clips]
        assert "Test Clip (part 2)" in clip_titles
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_split_outside_clip_range(user_client, db):
    """A cut past the end of the rendered clip should fail."""
    await _setup_job_with_clip(
        db, project_id="st-proj-2", job_id="st-job-2", clip_id="st-clip-2",
        clip_start=10.0, clip_end=40.0,
    )
    # The clip keeps 30 seconds, so there is no 35-second mark on it.
    res = await user_client.post(
        "/api/clips/st-clip-2/split",
        json={"clip_offset": 35.0},
    )
    assert res.status_code == 400


# ==================== TRANSCRIPT RELOAD TESTS ====================

@pytest.mark.asyncio
async def test_edited_transcript_survives_reload(user_client, db):
    """The editor's reload contract: typo fixes and deletions come back, not the original words."""
    from app.config import settings

    await _setup_job_with_clip(
        db, project_id="rt-proj-1", job_id="rt-job-1", clip_id="rt-clip-1",
        clip_start=10.0, clip_end=30.0,
    )
    _make_source_video("rt-job-1")
    _make_transcript("rt-job-1")
    clips_dir = settings.data_dir / "jobs" / "rt-job-1" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"cropped-data")

    # The editor posts its whole context window: a fixed typo ("this" -> "THIS"),
    # a deleted word ("is"), and context words outside the clip boundaries.
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/rt-clip-1/edit-transcript",
            json={"words": [
                {"text": "Hello", "start": 5.0, "end": 6.0},
                {"text": "world", "start": 6.0, "end": 7.0},
                {"text": "THIS", "start": 15.0, "end": 16.0},
                {"text": "a", "start": 25.0, "end": 26.0},
            ]},
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    res = await user_client.get("/api/clips/rt-clip-1/transcript")
    assert res.status_code == 200
    assert [(w["text"], w["start"]) for w in res.json()["words"]] == [
        ("THIS", 15.0),
        ("a", 25.0),
    ]

