"""Tests for Feature 3: Clip Merging.

Tests the POST /api/clips/merge endpoint which combines multiple clips
into a single merged video with optional transitions and multi-platform export.

Expected API contract (from frontend/docs):
  POST /api/clips/merge
  Body: {
    "clip_ids": ["id1", "id2", ...],
    "title": "Merged clip",
    "transition": "none" | "fade" | "dissolve",
    "transition_duration": 0.5,
    "platforms": ["instagram", "youtube", "tiktok"],
    "project_id": "optional"
  }
  Response: { "job_id": "...", "status": "processing" }
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from app.config import settings
from app.db_models import Project, JobRecord, ClipRecord, ClipExportRecord


# ==================== HELPERS ====================


async def _create_project(db, project_id="mg-proj-1", user_id="user-1", name="Merge Test"):
    project = Project(id=project_id, user_id=user_id, name=name)
    db.add(project)
    await db.flush()
    return project


async def _create_job_with_clips(
    db,
    project_id="mg-proj-1",
    job_id="mg-job-1",
    user_id="user-1",
    num_clips=2,
    clip_prefix="mg-clip",
):
    """Create a job with N clips and a source video on disk."""
    project = await _create_project(db, project_id=project_id, user_id=user_id)

    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type="youtube",
        status="complete",
        platforms="instagram,youtube",
    )
    db.add(job)
    await db.flush()

    clips = []
    for i in range(num_clips):
        clip = ClipRecord(
            id=f"{clip_prefix}-{i}",
            job_id=job_id,
            index=i,
            title=f"Clip {i + 1}",
            start_time=i * 30.0,
            end_time=(i + 1) * 30.0,
            duration=30.0,
            virality_score=7,
        )
        db.add(clip)
        clips.append(clip)

    await db.commit()

    # Create source video and clip files on disk
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"\x00\x00\x00\x1c" + b"\x00" * 24)

    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for i in range(num_clips):
        clip_name = f"clip_{i + 1:03d}_captioned.mp4"
        (clips_dir / clip_name).write_bytes(b"\x00\x00\x00\x1c" + b"\x00" * 24)

    return job, clips


def _merge_body(clip_ids, **overrides):
    """Build a merge request body with sensible defaults."""
    body = {
        "clip_ids": clip_ids,
        "title": "Merged clip",
        "transition": "none",
        "platforms": ["instagram", "youtube"],
    }
    body.update(overrides)
    return body


# ==================== BASIC MERGE TESTS ====================


@pytest.mark.asyncio
async def test_merge_two_clips_no_transition(user_client, db):
    """Merge two clips with no transition should return a job_id."""
    job, clips = await _create_job_with_clips(db, project_id="mg-proj-1", job_id="mg-job-1")
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data
    assert data.get("status") in ("processing", "queued", "complete")


@pytest.mark.asyncio
async def test_merge_three_clips(user_client, db):
    """Merge three clips should succeed."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-2", job_id="mg-job-2", num_clips=3, clip_prefix="mg3-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data


@pytest.mark.asyncio
async def test_merge_with_fade_transition(user_client, db):
    """Merge with fade transition and custom duration."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-3", job_id="mg-job-3", clip_prefix="mgf-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="fade", transition_duration=1.0),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data


@pytest.mark.asyncio
async def test_merge_with_dissolve_transition(user_client, db):
    """Merge with dissolve transition."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-4", job_id="mg-job-4", clip_prefix="mgd-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="dissolve", transition_duration=0.5),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data


@pytest.mark.asyncio
async def test_merge_with_custom_title(user_client, db):
    """Merge should use the provided title."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-5", job_id="mg-job-5", clip_prefix="mgt-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, title="My Custom Merge"),
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_merge_with_project_id(user_client, db):
    """Merge with project_id should associate the new job with that project."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-6", job_id="mg-job-6", clip_prefix="mgp-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, project_id="mg-proj-6"),
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_merge_all_platforms(user_client, db):
    """Merge with all three platforms plus universal."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-7", job_id="mg-job-7", clip_prefix="mgap-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, platforms=["instagram", "youtube", "tiktok"]),
    )
    assert res.status_code == 200


# ==================== VALIDATION TESTS ====================


@pytest.mark.asyncio
async def test_merge_requires_at_least_two_clips(user_client, db):
    """Merge with a single clip should fail."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-v1", job_id="mg-job-v1", num_clips=1, clip_prefix="mgv1-clip",
    )

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([clips[0].id]),
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_merge_empty_clip_ids(user_client):
    """Merge with empty clip_ids should fail."""
    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([]),
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_merge_missing_clip_ids(user_client):
    """Merge without clip_ids should fail."""
    res = await user_client.post(
        "/api/clips/merge",
        json={"title": "X", "platforms": ["instagram"]},
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_merge_missing_platforms_uses_defaults(user_client, db):
    """Merge without platforms should use default platforms."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-v4", job_id="mg-job-v4", clip_prefix="mgv4-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json={"clip_ids": clip_ids, "title": "Test"},
    )
    assert res.status_code == 200
    assert "job_id" in res.json()


@pytest.mark.asyncio
async def test_merge_empty_platforms(user_client, db):
    """Merge with empty platforms list should fail."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-v5", job_id="mg-job-v5", clip_prefix="mgv5-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, platforms=[]),
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_merge_nonexistent_clip_id(user_client, db):
    """Merge with a clip ID that doesn't exist should fail."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-v6", job_id="mg-job-v6", num_clips=1, clip_prefix="mgv6-clip",
    )

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([clips[0].id, "nonexistent-clip"]),
    )
    assert res.status_code in (400, 404)


@pytest.mark.asyncio
async def test_merge_invalid_transition(user_client, db):
    """Merge with invalid transition type should fail."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-v7", job_id="mg-job-v7", clip_prefix="mgv7-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="wipe"),
    )
    assert res.status_code == 400


# ==================== AUTH TESTS ====================


@pytest.mark.asyncio
async def test_merge_requires_auth(anon_client):
    """Merge endpoint requires authentication."""
    res = await anon_client.post(
        "/api/clips/merge",
        json=_merge_body(["clip-1", "clip-2"]),
    )
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_merge_requires_approved_user(pending_client):
    """Merge requires an approved user, not pending."""
    res = await pending_client.post(
        "/api/clips/merge",
        json=_merge_body(["clip-1", "clip-2"]),
    )
    assert res.status_code == 403


# ==================== ACCESS CONTROL TESTS ====================


@pytest.mark.asyncio
async def test_merge_other_users_clips(user_client, db):
    """User cannot merge clips belonging to another user."""
    # Create clips owned by a different user
    other_project = Project(id="mg-proj-ac1", user_id="other-user", name="Other")
    db.add(other_project)
    await db.flush()
    other_job = JobRecord(
        id="mg-job-ac1", user_id="other-user", project_id="mg-proj-ac1",
        source_type="youtube", status="complete",
    )
    db.add(other_job)
    await db.flush()
    clip1 = ClipRecord(
        id="mgac-clip-0", job_id="mg-job-ac1", index=0,
        title="Other 1", start_time=0, end_time=30, duration=30, virality_score=5,
    )
    clip2 = ClipRecord(
        id="mgac-clip-1", job_id="mg-job-ac1", index=1,
        title="Other 2", start_time=30, end_time=60, duration=30, virality_score=5,
    )
    db.add(clip1)
    db.add(clip2)
    await db.commit()

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(["mgac-clip-0", "mgac-clip-1"]),
    )
    assert res.status_code in (400, 403, 404)


@pytest.mark.asyncio
async def test_merge_mixed_ownership_clips(user_client, db):
    """User cannot merge clips from different owners."""
    # Create one clip owned by user, one by another
    own_job, own_clips = await _create_job_with_clips(
        db, project_id="mg-proj-ac2", job_id="mg-job-ac2", num_clips=1, clip_prefix="mgac2-own",
    )

    other_project = Project(id="mg-proj-ac3", user_id="other-user", name="Other")
    db.add(other_project)
    await db.flush()
    other_job = JobRecord(
        id="mg-job-ac3", user_id="other-user", project_id="mg-proj-ac3",
        source_type="youtube", status="complete",
    )
    db.add(other_job)
    await db.flush()
    other_clip = ClipRecord(
        id="mgac2-other-0", job_id="mg-job-ac3", index=0,
        title="Other Clip", start_time=0, end_time=30, duration=30, virality_score=5,
    )
    db.add(other_clip)
    await db.commit()

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([own_clips[0].id, "mgac2-other-0"]),
    )
    assert res.status_code in (400, 403, 404)


# ==================== CROSS-JOB MERGE TESTS ====================


@pytest.mark.asyncio
async def test_merge_clips_from_different_jobs(user_client, db):
    """Merge clips from different jobs should succeed (same owner)."""
    job1, clips1 = await _create_job_with_clips(
        db, project_id="mg-proj-cj1", job_id="mg-job-cj1", num_clips=1, clip_prefix="mgcj1-clip",
    )
    job2, clips2 = await _create_job_with_clips(
        db, project_id="mg-proj-cj2", job_id="mg-job-cj2", num_clips=1, clip_prefix="mgcj2-clip",
    )

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([clips1[0].id, clips2[0].id]),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data


# ==================== TRANSITION DURATION TESTS ====================


@pytest.mark.asyncio
async def test_merge_no_transition_ignores_duration(user_client, db):
    """When transition is 'none', transition_duration should be ignored."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-td1", job_id="mg-job-td1", clip_prefix="mgtd1-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="none", transition_duration=2.0),
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_merge_fade_default_duration(user_client, db):
    """Fade transition should work with default duration."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-td2", job_id="mg-job-td2", clip_prefix="mgtd2-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="fade"),
    )
    assert res.status_code == 200


# ==================== MANY CLIPS TEST ====================


@pytest.mark.asyncio
async def test_merge_five_clips(user_client, db):
    """Merge five clips should succeed."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-5c", job_id="mg-job-5c", num_clips=5, clip_prefix="mg5c-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, transition="fade", transition_duration=0.3),
    )
    assert res.status_code == 200
    data = res.json()
    assert "job_id" in data


# ==================== DUPLICATE CLIP ID TEST ====================


@pytest.mark.asyncio
async def test_merge_duplicate_clip_ids(user_client, db):
    """Merge with duplicate clip IDs is allowed (same clip used twice)."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-dup", job_id="mg-job-dup", clip_prefix="mgdup-clip",
    )

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body([clips[0].id, clips[0].id]),
    )
    # Duplicate IDs are allowed - the user may want the same clip twice in a compilation
    assert res.status_code == 200
    assert "job_id" in res.json()


# ==================== NONEXISTENT PROJECT TEST ====================


@pytest.mark.asyncio
async def test_merge_with_nonexistent_project(user_client, db):
    """Merge with a project_id that doesn't exist should fail."""
    job, clips = await _create_job_with_clips(
        db, project_id="mg-proj-np", job_id="mg-job-np", clip_prefix="mgnp-clip",
    )
    clip_ids = [c.id for c in clips]

    res = await user_client.post(
        "/api/clips/merge",
        json=_merge_body(clip_ids, project_id="nonexistent-project"),
    )
    assert res.status_code in (400, 404)
