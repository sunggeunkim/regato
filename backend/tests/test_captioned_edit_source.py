"""A captioned version must be burned onto the video the clip actually rendered.

A multi-segment clip has no plain ``{name}_cropped.mp4`` unless the render that
produced it wrote one. A file left under that name by an *earlier* render of the
same clip - one that had a different segment shape - is not the clip's video. The
old behaviour burned captions timed for the current clip onto that stale file and
returned 200, which is worse than failing: the user gets a plausible-looking video
whose captions do not match its audio.
"""

import json

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _mock_burn_captions(video_path, words, output_path, caption_style=None):
    """Stands in for ffmpeg, and demands what ffmpeg demands: a real input file."""
    assert video_path.exists(), f"burn_captions got a missing input: {video_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"captioned-from:" + video_path.read_bytes())
    return output_path


async def _seed_clip(db, *, job_id, clip_id, segments, edit_base_filename=None):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Captioned edit"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="ai",
    ))
    await db.flush()
    hull_start = segments[0][0]
    hull_end = segments[-1][1]
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="clip_001",
        title="Clip", start_time=hull_start, end_time=hull_end,
        duration=sum(e - s for s, e in segments),
        virality_score=7,
        segments=json.dumps([{"start": s, "end": e} for s, e in segments]),
        edit_base_filename=edit_base_filename,
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "transcript.json").write_text(json.dumps({
        "segments": [{"start": 0.0, "end": 60.0, "text": "hi", "words": [
            {"text": "hello", "start": 12.0, "end": 13.0},
            {"text": "again", "start": 31.0, "end": 32.0},
        ]}]
    }))
    return clips_dir


@pytest.mark.asyncio
async def test_a_stale_single_segment_render_is_never_captioned(user_client, db, monkeypatch):
    """The dangerous case: the leftover file exists, so the old code found it."""
    clips_dir = await _seed_clip(
        db, job_id="ce-job-1", clip_id="ce-clip-1",
        segments=[(10.0, 20.0), (30.0, 40.0)],
    )
    # Left behind by an earlier render of this clip as a single 10s-40s range.
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"stale-single-segment-render")

    calls = []

    def _spy(video_path, words, output_path, caption_style=None):
        calls.append(video_path)
        return _mock_burn_captions(video_path, words, output_path, caption_style)

    monkeypatch.setattr("app.services.captioner.burn_captions", _spy)

    res = await user_client.post(
        "/api/clips/ce-clip-1/generate-captioned-edit",
        json={"version_name": "v1"},
    )

    assert res.status_code == 409, res.text
    assert calls == [], f"captions were burned onto a stale render: {calls}"
    assert list(clips_dir.glob("*_captioned_v1.mp4")) == []
    assert list(clips_dir.glob("*_clean_v1.mp4")) == []
