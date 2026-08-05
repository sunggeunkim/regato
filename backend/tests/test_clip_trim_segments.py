"""Re-rendering a clip from an ordered list of source ranges.

The renderer has always been able to stitch several ranges into one clip - that
is what story mode produces - but the editing endpoint could only ever ask for a
single contiguous range. These drive the endpoint from the caller's side: give
it segments, get back a clip that is those segments and nothing in between.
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
    payload = input_path.read_bytes()
    if max_duration is not None:
        payload += f"|cap={max_duration}".encode()
    output_path.write_bytes(payload)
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


async def _setup_clip(db, *, job_id, clip_id, segments=None, preview_url=None):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Trim Test"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="ai",
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="clip_001",
        title="Test Clip", start_time=10.0, end_time=40.0, duration=30.0,
        virality_score=7,
        segments=json.dumps(segments) if segments else None,
        preview_url=preview_url or f"/api/clips/{job_id}/clip_001_captioned.mp4",
    ))
    await db.flush()
    await db.commit()

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "jobs" / job_id / "source.mp4").write_bytes(b"src")


async def _clip_json(client, job_id):
    res = await client.get(f"/api/jobs/{job_id}/clips")
    assert res.status_code == 200
    return res.json()["clips"][0]


@pytest.mark.asyncio
async def test_trimming_to_several_segments_keeps_only_those_ranges(user_client, db):
    """The clip becomes the segments asked for: the stored ranges match, the
    hull spans them, and the duration is their sum rather than the span."""
    await _setup_clip(db, job_id="ts-job-1", clip_id="ts-clip-1")

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-1/trim",
            json={"segments": [
                {"start": 12.0, "end": 20.0},
                {"start": 50.0, "end": 65.0},
            ]},
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-1")
    assert [(s["start"], s["end"]) for s in clip["segments"]] == [(12.0, 20.0), (50.0, 65.0)]
    assert clip["start_time"] == 12.0
    assert clip["end_time"] == 65.0
    assert clip["duration"] == pytest.approx(8.0 + 15.0)
    assert clip["duration"] < clip["end_time"] - clip["start_time"]


@pytest.mark.asyncio
async def test_a_trimmed_clip_previews_the_video_its_re_render_wrote(user_client, db):
    """A re-render writes the clip's preview under the render's own name, so the
    record has to be updated to it. Leaving the old name behind is the trap ADR
    0004 describes: a record naming a file this render never wrote.

    The clip starts out pointing at a `_preview.mp4`, the file a render with
    music or an intro writes. A trim re-renders with neither, so the finished
    clip is its own body and that is the file the record must name."""
    await _setup_clip(
        db,
        job_id="ts-job-prev",
        clip_id="ts-clip-prev",
        preview_url="/api/clips/ts-job-prev/clip_001_preview.mp4",
    )

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-prev/trim",
            json={"start_time": 12.0, "end_time": 20.0},
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-prev")
    assert clip["preview_url"] == "/api/clips/ts-job-prev/clip_001_captioned.mp4"


@pytest.mark.asyncio
async def test_the_rendered_clip_contains_each_range_and_omits_the_gap(user_client, db):
    """The stored numbers could be right while the video is wrong, so assert on
    what the renderer actually produced."""
    await _setup_clip(db, job_id="ts-job-2", clip_id="ts-clip-2")

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-2/trim",
            json={"segments": [
                {"start": 12.0, "end": 20.0},
                {"start": 50.0, "end": 65.0},
            ]},
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-2")
    export = clip["exports"][0]["download_url"]
    rendered = (await user_client.get(export)).content

    assert b"[12.0-20.0]" in rendered
    assert b"[50.0-65.0]" in rendered
    assert b"[20.0-50.0]" not in rendered, "the gap between segments was rendered"


@pytest.mark.asyncio
async def test_a_single_range_request_behaves_as_before(user_client, db):
    await _setup_clip(db, job_id="ts-job-3", clip_id="ts-clip-3")

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-3/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-3")
    assert clip["start_time"] == 15.0
    assert clip["end_time"] == 35.0
    assert clip["duration"] == pytest.approx(20.0)
    assert [(s["start"], s["end"]) for s in clip["segments"]] == [(15.0, 35.0)]


@pytest.mark.asyncio
async def test_the_minimum_duration_applies_to_the_total_not_each_segment(user_client, db):
    """A clip built from several short beats is legitimate even when no single
    beat clears the one-second bar."""
    await _setup_clip(db, job_id="ts-job-4", clip_id="ts-clip-4")

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-4/trim",
            json={"segments": [
                {"start": 10.0, "end": 10.6},
                {"start": 20.0, "end": 20.6},
            ]},
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-4")
    assert clip["duration"] == pytest.approx(1.2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,expected",
    [
        ({"segments": []}, "non-empty"),
        ({"segments": [{"start": 10.0, "end": 5.0}]}, "end greater than start"),
        (
            {"segments": [{"start": 10.0, "end": 20.0}, {"start": 15.0, "end": 25.0}]},
            "must not overlap",
        ),
        # Overlapping the other way round: the second range starts before the
        # first one ends, which the list order hides.
        (
            {"segments": [{"start": 50.0, "end": 60.0}, {"start": 45.0, "end": 55.0}]},
            "must not overlap",
        ),
        ({"segments": [{"start": 10.0}]}, "start and end"),
        (
            {"segments": [{"start": 10.0, "end": 20.0}], "start_time": 1.0, "end_time": 2.0},
            "not both",
        ),
        ({"segments": [{"start": -5.0, "end": 10.0}]}, "start of 0 or greater"),
        ({"segments": [{"start": "abc", "end": 10.0}]}, "non-numeric"),
        ({"start_time": "abc", "end_time": 5.0}, "non-numeric"),
        ({"start_time": -5.0, "end_time": 10.0}, "start of 0 or greater"),
        (
            {"segments": [{"start": i * 2.0, "end": i * 2.0 + 1.0} for i in range(51)]},
            "at most 50 segments",
        ),
        # JSON allows the NaN and Infinity literals, and httpx refuses to encode
        # them, so these go over the wire as raw request bodies.
        ('{"segments": [{"start": NaN, "end": NaN}]}', "finite"),
        ('{"segments": [{"start": 10.0, "end": Infinity}]}', "finite"),
        ('{"start_time": NaN, "end_time": 30.0}', "finite"),
    ],
)
async def test_invalid_segment_requests_are_rejected(user_client, db, body, expected):
    job_id = f"ts-bad-{abs(hash(str(body))) % 10000}"
    await _setup_clip(db, job_id=job_id, clip_id=f"{job_id}-clip")

    url = f"/api/clips/{job_id}-clip/trim"
    if isinstance(body, str):
        res = await user_client.post(
            url, content=body, headers={"content-type": "application/json"}
        )
    else:
        res = await user_client.post(url, json=body)
    assert res.status_code == 400
    assert expected in res.json()["detail"]


@pytest.mark.asyncio
async def test_the_order_the_user_arranged_is_kept(user_client, db):
    """A clip may play a later moment first, and the editor lets a user say so.

    The list is playback order, and the renderer stitches it in the order given.
    Requiring it to ascend in source time made the reorder buttons produce a save
    the backend refused, so the one thing a viewer notices about a story clip -
    the order of its beats - could be arranged but never kept.
    """
    await _setup_clip(db, job_id="ts-job-9", clip_id="ts-clip-9")
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/ts-clip-9/trim",
            json={"segments": [{"start": 30.0, "end": 40.0}, {"start": 10.0, "end": 20.0}]},
        )
        assert res.status_code == 200, res.text
    finally:
        _stop_patches(patchers)

    clip = await _clip_json(user_client, "ts-job-9")
    assert clip["segments"] == [
        {"start": 30.0, "end": 40.0},
        {"start": 10.0, "end": 20.0},
    ], "stored as arranged, not sorted back into source order"

    from app.config import settings
    rendered = settings.data_dir / "jobs" / "ts-job-9" / "clips" / "clip_001_captioned.mp4"
    assert rendered.read_bytes() == b"[30.0-40.0][10.0-20.0]", "and rendered in that order"
