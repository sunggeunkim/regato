"""Splitting a clip that is made of several segments.

Split takes a position on the rendered clip - where the playhead sits in the
video the user is watching - and produces two clips. When the clip is a single
range that is the same thing as a source time. When it is several ranges the
segments have to be partitioned between the halves.

Split also renders each half, and it has been naming those renders from an
integer index rather than from the clip's own recorded name - so splitting a
story clip wrote its half into files the clip does not point at.
"""

import json
from unittest.mock import patch

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _mock_crop_range_to_vertical(source, start, end, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(f"[{start}-{end}]".encode())
    return output


def _mock_merge_clips(paths, output, transition="cut"):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"".join(p.read_bytes() for p in paths))
    return output


def _mock_export_for_platform(input_path, platform, output_path, max_duration=None):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


def _mock_write_frame_thumbnail(video_path, timestamp, output_path, width=480):
    """Stands in for ffmpeg's still cut, and demands a real input the way it does."""
    from pathlib import Path as _Path
    assert _Path(video_path).exists(), f"no video to cut a still from: {video_path}"
    _Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    _Path(output_path).write_bytes(b"jpeg")
    return _Path(output_path)


_patches = {
    "app.services.cropper.crop_range_to_vertical": _mock_crop_range_to_vertical,
    "app.services.ffmpeg_utils.write_frame_thumbnail": _mock_write_frame_thumbnail,
    "app.services.merger.merge_clips": _mock_merge_clips,
    "app.services.exporter.export_for_platform": _mock_export_for_platform,
}


def _apply_patches():
    started = []
    for target, replacement in _patches.items():
        p = patch(target, side_effect=replacement)
        p.start()
        started.append(p)
    return started


def _stop_patches(patchers):
    for p in patchers:
        p.stop()


async def _setup(db, *, job_id, clip_id, segments, artifact_name="clip_001"):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Split Test"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="story",
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name=artifact_name,
        title="Clip", description="d",
        start_time=min(s for s, _ in segments), end_time=max(e for _, e in segments),
        duration=sum(e - s for s, e in segments),
        virality_score=7,
        segments=json.dumps([{"start": s, "end": e} for s, e in segments]),
        preview_url=f"/api/clips/{job_id}/{artifact_name}_captioned.mp4",
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"src")
    return job_dir / "clips"


async def _clips(client, job_id):
    res = await client.get(f"/api/jobs/{job_id}/clips")
    assert res.status_code == 200
    return sorted(res.json()["clips"], key=lambda c: c["index"])


@pytest.mark.asyncio
async def test_splitting_at_a_segment_boundary_partitions_the_segments(user_client, db):
    """Three segments split on the seam between the first and second: one half
    gets the first segment, the other gets the remaining two."""
    await _setup(
        db, job_id="sps-job-1", clip_id="sps-clip-1",
        segments=[(10.0, 20.0), (50.0, 60.0), (80.0, 90.0)],
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-1/split", json={"clip_offset": 10.0}
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    first, second = await _clips(user_client, "sps-job-1")
    assert [(s["start"], s["end"]) for s in first["segments"]] == [(10.0, 20.0)]
    assert [(s["start"], s["end"]) for s in second["segments"]] == [(50.0, 60.0), (80.0, 90.0)]
    assert first["duration"] == pytest.approx(10.0)
    assert second["duration"] == pytest.approx(20.0)


@pytest.mark.asyncio
async def test_splitting_inside_a_segment_divides_that_segment(user_client, db):
    await _setup(
        db, job_id="sps-job-2", clip_id="sps-clip-2",
        segments=[(10.0, 20.0), (50.0, 60.0)],
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-2/split", json={"clip_offset": 15.0}
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    first, second = await _clips(user_client, "sps-job-2")
    assert [(s["start"], s["end"]) for s in first["segments"]] == [(10.0, 20.0), (50.0, 55.0)]
    assert [(s["start"], s["end"]) for s in second["segments"]] == [(55.0, 60.0)]
    assert first["duration"] == pytest.approx(15.0)
    assert second["duration"] == pytest.approx(5.0)


@pytest.mark.asyncio
async def test_a_source_time_is_no_longer_accepted(user_client, db):
    """Source time is exactly the form that could name a moment the clip does
    not contain, such as the gap between 20 and 50 here. An old caller sending
    one is told what replaced it rather than having it silently misread."""
    await _setup(
        db, job_id="sps-job-3", clip_id="sps-clip-3",
        segments=[(10.0, 20.0), (50.0, 60.0)],
    )

    res = await user_client.post(
        "/api/clips/sps-clip-3/split", json={"split_time": 35.0}
    )
    assert res.status_code == 400
    assert "clip_offset" in res.json()["detail"]

    assert len(await _clips(user_client, "sps-job-3")) == 1


@pytest.mark.asyncio
async def test_splitting_a_story_clip_renders_the_original_half_under_its_own_name(
    user_client, db
):
    """The original half keeps the clip's recorded name, so its preview shows
    the split result rather than the pre-split video."""
    clips_dir = await _setup(
        db, job_id="sps-job-4", clip_id="sps-clip-4",
        segments=[(10.0, 40.0)], artifact_name="story_001",
    )
    (clips_dir / "story_001_captioned.mp4").write_bytes(b"pre-split")

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-4/split", json={"clip_offset": 15.0}
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    first, _ = await _clips(user_client, "sps-job-4")
    preview = await user_client.get(first["preview_url"])
    assert preview.status_code == 200
    assert preview.content != b"pre-split", "the preview still plays the pre-split video"
    assert b"[10.0-25.0]" in preview.content


@pytest.mark.asyncio
async def test_both_halves_record_the_name_they_were_rendered_under(user_client, db):
    """Neither half may rely on the index-derived fallback matching by luck."""
    clips_dir = await _setup(
        db, job_id="sps-job-5", clip_id="sps-clip-5",
        segments=[(10.0, 40.0)], artifact_name="story_001",
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-5/split", json={"clip_offset": 15.0}
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    from app.db_models import ClipRecord as CR
    from sqlalchemy import select

    rows = (await db.execute(select(CR).where(CR.job_id == "sps-job-5"))).scalars().all()
    recorded = {row.index: row.artifact_name for row in rows}
    assert recorded == {0: "story_001", 1: "clip_002"}

    for index, name in recorded.items():
        rendered = clips_dir / f"{name}_captioned.mp4"
        assert rendered.exists(), f"clip {index} records {name} but nothing was rendered there"


@pytest.mark.asyncio
async def test_the_bounds_are_measured_on_footage_kept_not_on_the_span(user_client, db):
    """This clip spans 110 seconds of video and keeps 60.3 of them.

    Both ends prove the same thing. A cut 0.6 seconds in is 0.6 seconds of
    footage however far apart the pieces sit, so it is refused. A cut 59.8 in
    is a third of the way across the span but 0.5 from the end of what plays,
    so it is refused too - measuring against the span would have allowed it.
    """
    await _setup(
        db, job_id="sps-job-7", clip_id="sps-clip-7",
        segments=[(10.0, 10.3), (60.0, 120.0)],
    )

    near_start = await user_client.post(
        "/api/clips/sps-clip-7/split", json={"clip_offset": 0.6}
    )
    assert near_start.status_code == 400, near_start.text
    assert "after the start of the clip" in near_start.json()["detail"]

    near_end = await user_client.post(
        "/api/clips/sps-clip-7/split", json={"clip_offset": 59.8}
    )
    assert near_end.status_code == 400, near_end.text
    assert "before the end of the clip" in near_end.json()["detail"]

    assert len(await _clips(user_client, "sps-job-7")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "offset,expected",
    [
        ('"halfway"', "must be a number"),
        ("NaN", "must be a finite number"),
        ("Infinity", "must be a finite number"),
        ("-Infinity", "must be a finite number"),
    ],
)
async def test_an_offset_that_is_not_a_real_number_is_refused(
    user_client, db, offset, expected
):
    """Said plainly, rather than as a 500 or as arithmetic on nonsense.

    A word where a number belongs used to reach float() and come back as a 500.
    NaN converts fine and slips past both bounds, because every comparison
    against it is false, and was only caught after the partition by the
    minimum-duration rule - which reported a half that "would keep only nan
    seconds", describing the arithmetic rather than the mistake.
    """
    await _setup(
        db, job_id="sps-job-9", clip_id="sps-clip-9", segments=[(10.0, 40.0)],
    )

    res = await user_client.post(
        "/api/clips/sps-clip-9/split",
        content=f'{{"clip_offset": {offset}}}',
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 400, res.text
    assert expected in res.json()["detail"]

    assert len(await _clips(user_client, "sps-job-9")) == 1


@pytest.mark.asyncio
async def test_splitting_a_single_segment_clip_is_unchanged(user_client, db):
    await _setup(
        db, job_id="sps-job-6", clip_id="sps-clip-6", segments=[(10.0, 40.0)],
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-6/split", json={"clip_offset": 15.0}
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    first, second = await _clips(user_client, "sps-job-6")
    assert (first["start_time"], first["end_time"]) == (10.0, 25.0)
    assert (second["start_time"], second["end_time"]) == (25.0, 40.0)
    assert [(s["start"], s["end"]) for s in first["segments"]] == [(10.0, 25.0)]
    assert [(s["start"], s["end"]) for s in second["segments"]] == [(25.0, 40.0)]


@pytest.mark.asyncio
async def test_splitting_a_non_chronological_clip_cuts_where_the_viewer_is(user_client, db):
    """A clip may open on a later moment than it closes on, and that is still
    splittable: the viewer's playhead runs 0 to the clip's duration and every
    position on it belongs to exactly one segment.

    Here the clip plays 90-100 first and 10-20 second. Fifteen seconds in, the
    viewer is five seconds into the second piece, at source time 15.
    """
    await _setup(
        db, job_id="sps-job-8", clip_id="sps-clip-8",
        segments=[(90.0, 100.0), (10.0, 20.0)],
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/sps-clip-8/split", json={"clip_offset": 15.0}
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    first, second = await _clips(user_client, "sps-job-8")
    assert [(s["start"], s["end"]) for s in first["segments"]] == [(90.0, 100.0), (10.0, 15.0)]
    assert [(s["start"], s["end"]) for s in second["segments"]] == [(15.0, 20.0)]
