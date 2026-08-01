"""Asking for a version without captions should not produce a captioned one.

The endpoint saves two files per version: one with captions burned in and one
clean. `burn_captions=False` is the caller saying they only want the clean one -
burning captions anyway costs a full re-encode of a file nobody asked for.
"""

import json
from unittest.mock import patch

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _mock_burn_captions(video_path, words, output_path, caption_style=None):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"captioned")
    return output_path


async def _setup(db, *, job_id, clip_id):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Burn Flag"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="ai",
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="clip_001",
        title="Clip", start_time=10.0, end_time=40.0, duration=30.0,
        virality_score=7,
        segments=json.dumps([{"start": 10.0, "end": 40.0}]),
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"cropped")
    (job_dir / "transcript.json").write_text(json.dumps({
        "segments": [{"start": 0.0, "end": 60.0, "text": "hi", "words": [
            {"text": "hello", "start": 12.0, "end": 13.0},
        ]}]
    }))
    return clips_dir


@pytest.mark.asyncio
async def test_a_version_without_captions_skips_the_caption_burn(user_client, db):
    clips_dir = await _setup(db, job_id="bf-job-1", clip_id="bf-clip-1")

    with patch(
        "app.services.captioner.burn_captions", side_effect=_mock_burn_captions
    ) as burn:
        res = await user_client.post(
            "/api/clips/bf-clip-1/generate-captioned-edit",
            json={"version_name": "clean only", "burn_captions": False},
        )
        assert res.status_code == 200, res.text

    assert burn.call_count == 0, "captions were burned for a clean-only version"
    assert res.json()["captioned_filename"] is None
    assert list(clips_dir.glob("*_captioned_*.mp4")) == []


@pytest.mark.asyncio
async def test_a_version_with_captions_still_burns_them(user_client, db):
    """The flag defaults to True, so the existing behaviour is unchanged."""
    await _setup(db, job_id="bf-job-2", clip_id="bf-clip-2")

    with patch(
        "app.services.captioner.burn_captions", side_effect=_mock_burn_captions
    ) as burn:
        res = await user_client.post(
            "/api/clips/bf-clip-2/generate-captioned-edit",
            json={"version_name": "with captions"},
        )
        assert res.status_code == 200, res.text

    assert burn.call_count == 1
    assert res.json()["captioned_filename"] is not None


@pytest.mark.asyncio
async def test_a_non_boolean_burn_captions_is_rejected(user_client, db):
    """The string "false" is truthy, so silently coercing it would burn captions -
    the opposite of what the caller asked for, at the cost of a full re-encode."""
    clips_dir = await _setup(db, job_id="bf-job-6", clip_id="bf-clip-6")

    with patch(
        "app.services.captioner.burn_captions", side_effect=_mock_burn_captions
    ) as burn:
        res = await user_client.post(
            "/api/clips/bf-clip-6/generate-captioned-edit",
            json={"version_name": "stringly typed", "burn_captions": "false"},
        )

    assert res.status_code == 400, res.text
    assert burn.call_count == 0
    assert list(clips_dir.glob("*_captioned_*.mp4")) == []


@pytest.mark.asyncio
async def test_a_clean_only_version_is_still_listed_and_restorable(user_client, db):
    """A version with no captioned file must not break the version list or the
    restore path, which both read that filename."""
    await _setup(db, job_id="bf-job-3", clip_id="bf-clip-3")

    with patch("app.services.captioner.burn_captions", side_effect=_mock_burn_captions):
        res = await user_client.post(
            "/api/clips/bf-clip-3/generate-captioned-edit",
            json={"version_name": "clean only", "burn_captions": False},
        )
        assert res.status_code == 200

    listing = await user_client.get("/api/clips/bf-clip-3/versions")
    assert listing.status_code == 200
    names = [v["name"] for v in listing.json()["versions"]]
    assert "clean only" in names

    detail = await user_client.get("/api/clips/bf-clip-3/version/clean only")
    assert detail.status_code == 200


@pytest.mark.asyncio
async def test_a_clean_only_version_reports_no_captioned_url(user_client, db):
    """A URL built from a missing filename would point at /None, which looks
    like a real link and 404s when followed."""
    await _setup(db, job_id="bf-job-4", clip_id="bf-clip-4")

    with patch("app.services.captioner.burn_captions", side_effect=_mock_burn_captions):
        res = await user_client.post(
            "/api/clips/bf-clip-4/generate-captioned-edit",
            json={"version_name": "clean only", "burn_captions": False},
        )
        assert res.status_code == 200

    body = res.json()
    assert body["captioned_url"] is None
    assert body["clean_url"].endswith(".mp4")


@pytest.mark.asyncio
async def test_deleting_a_clean_only_version_succeeds(user_client, db):
    """Cleanup walks the version's filenames; a missing one must not break it."""
    await _setup(db, job_id="bf-job-5", clip_id="bf-clip-5")

    with patch("app.services.captioner.burn_captions", side_effect=_mock_burn_captions):
        res = await user_client.post(
            "/api/clips/bf-clip-5/generate-captioned-edit",
            json={"version_name": "clean only", "burn_captions": False},
        )
        assert res.status_code == 200

    res = await user_client.delete("/api/clips/bf-clip-5/version/clean only")
    assert res.status_code == 200, res.text
