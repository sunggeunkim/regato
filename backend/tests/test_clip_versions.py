import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.config import settings
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project


# ---------- Helpers ----------

async def _setup_job_with_clip(
    db,
    project_id="cv-proj",
    job_id="cv-job",
    clip_id="cv-clip",
    user_id="user-1",
    clip_start=10.0,
    clip_end=40.0,
):
    """Create a project, job, and clip for version tests."""
    project = Project(id=project_id, user_id=user_id, name="Version Test")
    db.add(project)
    await db.flush()

    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type="upload",
        status="complete",
        platforms="instagram,youtube",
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

    for platform in ("instagram", "youtube"):
        export = ClipExportRecord(
            clip_id=clip_id,
            platform=platform,
            filename=f"clip_001_{platform}.mp4",
            file_size_bytes=1000,
            download_url=f"/api/clips/{job_id}/clip_001_{platform}.mp4",
        )
        db.add(export)

    await db.commit()
    return job, clip


def _create_version_metadata(job_id, clip_name, versions, active_version):
    """Write version metadata to disk and return the path."""
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    metadata = {
        "versions": versions,
        "active_version": active_version,
    }
    path = clips_dir / f"{clip_name}_versions.json"
    path.write_text(json.dumps(metadata, indent=2))
    return path


def _create_version_files(job_id, clip_name, safe_name):
    """Create dummy files for a version and return list of paths."""
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    filenames = [
        f"{clip_name}_captioned_{safe_name}.mp4",
        f"{clip_name}_clean_{safe_name}.mp4",
        f"{clip_name}_transcript_{safe_name}.json",
        f"{clip_name}_caption_style_{safe_name}.json",
    ]
    paths = []
    for fn in filenames:
        p = clips_dir / fn
        p.write_bytes(b"dummy-data")
        paths.append(p)
    return paths


# Storage operations are no-ops in test mode (storage_backend=local), so
# patching them out is unnecessary. These shims stay as empty callables so
# the existing tests' apply/stop bracketing is harmless.

def _apply_patches():
    return []


def _stop_patches(patchers):
    for p in patchers:
        p.stop()


def _write_job_transcript(job_id, segments):
    """Write a job transcript with absolute word timestamps."""
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "transcript.json").write_text(json.dumps({"segments": segments}))


def _write_version_transcript(job_id, clip_name, safe_name, words):
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    path = clips_dir / f"{clip_name}_transcript_{safe_name}.json"
    path.write_text(json.dumps({"words": words}))
    return path


# ==================== TIMEBASE TESTS ====================


@pytest.mark.asyncio
async def test_generate_version_persists_absolute_words_and_burns_relative(user_client, db):
    """Version transcripts are absolute; caption burn-in gets clip-relative words."""
    await _setup_job_with_clip(db, project_id="tb-proj-1", job_id="tb-job-1", clip_id="tb-clip-1")

    _write_job_transcript("tb-job-1", [
        {
            "start": 10.0,
            "end": 40.0,
            "text": "hello world",
            "words": [
                {"text": "hello", "start": 12.0, "end": 12.5},
                {"text": "world", "start": 30.0, "end": 30.5},
            ],
        },
    ])

    clips_dir = settings.data_dir / "jobs" / "tb-job-1" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"cropped-data")

    burned = {}

    def _fake_burn(video_path, words, output_path, caption_style=None):
        burned["words"] = [(w.text, w.start, w.end) for w in words]
        output_path.write_bytes(b"captioned-data")
        return output_path

    with patch("app.services.captioner.burn_captions", side_effect=_fake_burn):
        res = await user_client.post(
            "/api/clips/tb-clip-1/generate-captioned-edit",
            json={"version_name": "v1"},
        )
    assert res.status_code == 200, res.text

    # Burn-in receives clip-relative times (cropped video starts at 0:00)
    assert burned["words"] == [("hello", 2.0, 2.5), ("world", 20.0, 20.5)]

    # Persisted transcript keeps absolute source times
    saved = json.loads((clips_dir / "clip_001_transcript_v1.json").read_text())
    assert [(w["text"], w["start"], w["end"]) for w in saved["words"]] == [
        ("hello", 12.0, 12.5),
        ("world", 30.0, 30.5),
    ]

    metadata = json.loads((clips_dir / "clip_001_versions.json").read_text())
    assert metadata["versions"][0]["timebase"] == "absolute"

    # And the endpoint reads them back unchanged
    res = await user_client.get("/api/clips/tb-clip-1/version/v1")
    assert res.status_code == 200
    assert [(w["text"], w["start"]) for w in res.json()["words"]] == [("hello", 12.0), ("world", 30.0)]


@pytest.mark.asyncio
async def test_version_data_shifts_legacy_relative_words(user_client, db):
    """A legacy version file (no timebase, clip-relative) is returned as absolute."""
    await _setup_job_with_clip(db, project_id="tb-proj-2", job_id="tb-job-2", clip_id="tb-clip-2")

    versions = [
        {
            "name": "legacy",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_legacy.mp4",
            "clean_filename": "clip_001_clean_legacy.mp4",
            "transcript_filename": "clip_001_transcript_legacy.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("tb-job-2", "clip_001", versions, active_version="legacy")
    _write_version_transcript("tb-job-2", "clip_001", "legacy", [
        {"text": "hello", "start": 2.0, "end": 2.5},
        {"text": "world", "start": 20.0, "end": 20.5},
    ])

    res = await user_client.get("/api/clips/tb-clip-2/version/legacy")
    assert res.status_code == 200
    assert [(w["text"], w["start"], w["end"]) for w in res.json()["words"]] == [
        ("hello", 12.0, 12.5),
        ("world", 30.0, 30.5),
    ]


@pytest.mark.asyncio
async def test_version_data_shifts_late_starting_legacy_relative_words(user_client, db):
    """Relative words that also fit the clip range unshifted are resolved by the job transcript.

    Clip 10-40 with a legacy relative transcript starting at 12s: both readings
    (12s and 22s) sit inside the boundaries, so containment alone cannot tell
    them apart. The job transcript has words at 22s/28s and none at 12s/18s.
    """
    await _setup_job_with_clip(db, project_id="tb-proj-5", job_id="tb-job-5", clip_id="tb-clip-5")

    _write_job_transcript("tb-job-5", [
        {
            "start": 10.0,
            "end": 40.0,
            "text": "hello world",
            "words": [
                {"text": "hello", "start": 22.0, "end": 22.5},
                {"text": "world", "start": 28.0, "end": 28.5},
            ],
        },
    ])

    versions = [
        {
            "name": "legacy-late",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_legacy_late.mp4",
            "clean_filename": "clip_001_clean_legacy_late.mp4",
            "transcript_filename": "clip_001_transcript_legacy_late.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("tb-job-5", "clip_001", versions, active_version="legacy-late")
    _write_version_transcript("tb-job-5", "clip_001", "legacy_late", [
        {"text": "HELLO", "start": 12.0, "end": 12.5},
        {"text": "world", "start": 18.0, "end": 18.5},
    ])

    res = await user_client.get("/api/clips/tb-clip-5/version/legacy-late")
    assert res.status_code == 200
    assert [(w["text"], w["start"], w["end"]) for w in res.json()["words"]] == [
        ("HELLO", 22.0, 22.5),
        ("world", 28.0, 28.5),
    ]


@pytest.mark.asyncio
async def test_version_data_leaves_legacy_absolute_words_alone(user_client, db):
    """A legacy file already in absolute time (e.g. auto-migrated Original) is untouched."""
    await _setup_job_with_clip(db, project_id="tb-proj-3", job_id="tb-job-3", clip_id="tb-clip-3")

    versions = [
        {
            "name": "Original",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned.mp4",
            "clean_filename": "clip_001_clean_original.mp4",
            "transcript_filename": "clip_001_transcript_original.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("tb-job-3", "clip_001", versions, active_version="Original")
    _write_version_transcript("tb-job-3", "clip_001", "original", [
        {"text": "hello", "start": 12.0, "end": 12.5},
        {"text": "world", "start": 30.0, "end": 30.5},
    ])

    res = await user_client.get("/api/clips/tb-clip-3/version/Original")
    assert res.status_code == 200
    assert [(w["text"], w["start"], w["end"]) for w in res.json()["words"]] == [
        ("hello", 12.0, 12.5),
        ("world", 30.0, 30.5),
    ]


@pytest.mark.asyncio
async def test_version_data_without_boundaries_falls_back_to_clip(user_client, db):
    """Metadata predating the boundaries field must not 500."""
    await _setup_job_with_clip(db, project_id="tb-proj-4", job_id="tb-job-4", clip_id="tb-clip-4")

    versions = [
        {
            "name": "old",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_old.mp4",
            "clean_filename": "clip_001_clean_old.mp4",
            "transcript_filename": "clip_001_transcript_old.json",
            "caption_style_filename": None,
        },
    ]
    _create_version_metadata("tb-job-4", "clip_001", versions, active_version="old")
    _write_version_transcript("tb-job-4", "clip_001", "old", [
        {"text": "hello", "start": 2.0, "end": 2.5},
    ])

    res = await user_client.get("/api/clips/tb-clip-4/version/old")
    assert res.status_code == 200
    data = res.json()
    # A version saved before segments were recorded reports its hull as a single
    # segment, so callers never have to know whether a version predates them.
    assert data["boundaries"] == {
        "start_time": 10.0,
        "end_time": 40.0,
        "segments": [{"start": 10.0, "end": 40.0}],
    }
    assert data["words"][0]["start"] == 12.0


# ==================== DELETE VERSION TESTS ====================


@pytest.mark.asyncio
async def test_delete_non_active_version(user_client, db):
    """Deleting a non-active version should not change the active version."""
    await _setup_job_with_clip(db, project_id="dv-proj-1", job_id="dv-job-1", clip_id="dv-clip-1")

    versions = [
        {
            "name": "v1",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_v1.mp4",
            "clean_filename": "clip_001_clean_v1.mp4",
            "transcript_filename": "clip_001_transcript_v1.json",
            "caption_style_filename": "clip_001_caption_style_v1.json",
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
        {
            "name": "v2",
            "created_at": "2024-01-02T00:00:00Z",
            "captioned_filename": "clip_001_captioned_v2.mp4",
            "clean_filename": "clip_001_clean_v2.mp4",
            "transcript_filename": "clip_001_transcript_v2.json",
            "caption_style_filename": "clip_001_caption_style_v2.json",
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("dv-job-1", "clip_001", versions, active_version="v2")
    _create_version_files("dv-job-1", "clip_001", "v1")
    _create_version_files("dv-job-1", "clip_001", "v2")

    patchers = _apply_patches()
    try:
        res = await user_client.delete("/api/clips/dv-clip-1/version/v1")
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["deleted_version"] == "v1"
        assert data["active_version"] == "v2"
        assert data["versions_remaining"] == 1
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_delete_active_version_falls_back(user_client, db):
    """Deleting the active version should fall back to the last remaining version."""
    await _setup_job_with_clip(db, project_id="dv-proj-2", job_id="dv-job-2", clip_id="dv-clip-2")

    versions = [
        {
            "name": "v1",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_v1.mp4",
            "clean_filename": "clip_001_clean_v1.mp4",
            "transcript_filename": "clip_001_transcript_v1.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
        {
            "name": "v2",
            "created_at": "2024-01-02T00:00:00Z",
            "captioned_filename": "clip_001_captioned_v2.mp4",
            "clean_filename": "clip_001_clean_v2.mp4",
            "transcript_filename": "clip_001_transcript_v2.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("dv-job-2", "clip_001", versions, active_version="v2")
    _create_version_files("dv-job-2", "clip_001", "v1")
    _create_version_files("dv-job-2", "clip_001", "v2")

    patchers = _apply_patches()
    try:
        res = await user_client.delete("/api/clips/dv-clip-2/version/v2")
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["deleted_version"] == "v2"
        assert data["active_version"] == "v1"  # Falls back to last remaining
        assert data["versions_remaining"] == 1
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_delete_only_version_active_becomes_null(user_client, db):
    """Deleting the only version should set active_version to null."""
    await _setup_job_with_clip(db, project_id="dv-proj-3", job_id="dv-job-3", clip_id="dv-clip-3")

    versions = [
        {
            "name": "sole",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_sole.mp4",
            "clean_filename": "clip_001_clean_sole.mp4",
            "transcript_filename": "clip_001_transcript_sole.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("dv-job-3", "clip_001", versions, active_version="sole")
    _create_version_files("dv-job-3", "clip_001", "sole")

    patchers = _apply_patches()
    try:
        res = await user_client.delete("/api/clips/dv-clip-3/version/sole")
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["active_version"] is None
        assert data["versions_remaining"] == 0
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_delete_version_not_found(user_client, db):
    """Deleting a nonexistent version should return 404."""
    await _setup_job_with_clip(db, project_id="dv-proj-4", job_id="dv-job-4", clip_id="dv-clip-4")

    versions = [
        {
            "name": "v1",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_v1.mp4",
            "clean_filename": "clip_001_clean_v1.mp4",
            "transcript_filename": "clip_001_transcript_v1.json",
            "caption_style_filename": None,
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("dv-job-4", "clip_001", versions, active_version="v1")

    patchers = _apply_patches()
    try:
        res = await user_client.delete("/api/clips/dv-clip-4/version/nonexistent")
        assert res.status_code == 404
        assert "not found" in res.json()["detail"]
    finally:
        _stop_patches(patchers)


@pytest.mark.asyncio
async def test_delete_version_clip_not_found(user_client):
    """Deleting a version on a nonexistent clip should return 404."""
    res = await user_client.delete("/api/clips/nonexistent/version/v1")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_delete_version_other_user(user_client, db):
    """User cannot delete versions on another user's clip."""
    project = Project(id="dv-proj-6", user_id="other-user", name="Other")
    db.add(project)
    await db.flush()
    job = JobRecord(
        id="dv-job-6", user_id="other-user", project_id="dv-proj-6",
        source_type="youtube", status="complete",
    )
    db.add(job)
    await db.flush()
    clip = ClipRecord(
        id="dv-clip-6", job_id="dv-job-6", index=0, title="Other Clip",
        start_time=0, end_time=30, duration=30, virality_score=5,
    )
    db.add(clip)
    await db.commit()

    res = await user_client.delete("/api/clips/dv-clip-6/version/v1")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_delete_version_requires_auth(anon_client):
    """Unauthenticated request should return 401."""
    res = await anon_client.delete("/api/clips/any/version/v1")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_delete_version_removes_local_files(user_client, db):
    """Verify that local files are actually removed after deletion."""
    await _setup_job_with_clip(db, project_id="dv-proj-8", job_id="dv-job-8", clip_id="dv-clip-8")

    versions = [
        {
            "name": "to-delete",
            "created_at": "2024-01-01T00:00:00Z",
            "captioned_filename": "clip_001_captioned_to_delete.mp4",
            "clean_filename": "clip_001_clean_to_delete.mp4",
            "transcript_filename": "clip_001_transcript_to_delete.json",
            "caption_style_filename": "clip_001_caption_style_to_delete.json",
            "boundaries": {"start_time": 10.0, "end_time": 40.0},
        },
    ]
    _create_version_metadata("dv-job-8", "clip_001", versions, active_version="to-delete")
    file_paths = _create_version_files("dv-job-8", "clip_001", "to_delete")

    # Verify files exist before delete
    for p in file_paths:
        assert p.exists(), f"Expected {p} to exist before delete"

    patchers = _apply_patches()
    try:
        res = await user_client.delete("/api/clips/dv-clip-8/version/to-delete")
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    # Verify files are gone
    for p in file_paths:
        assert not p.exists(), f"Expected {p} to be deleted"
