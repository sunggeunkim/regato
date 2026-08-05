"""Scene thumbnails are postage stamps, and are cut like it.

A detected hour of video runs to hundreds of scenes, and the scene picker draws
every one of them in a grid cell a couple of hundred pixels across. Written at
the source's own resolution each of those was a full-size JPEG, and cut one
after the other the whole set was a serial queue of ffmpeg runs - so the picker
waited minutes for pictures it then had to pull down by the hundred megabytes.

These tests pin both halves of the fix with real ffmpeg where the output is the
point: a thumbnail is capped at ``THUMB_WIDTH`` and is a fraction of the size of
the full-resolution one it replaces, and the fan-out really does cut several at
once while still leaving a scene that fails without one.
"""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.scene_detector import (
    THUMB_CONCURRENCY,
    THUMB_WIDTH,
    build_thumbnail_command,
    extract_scene_thumbnail,
    write_scene_thumbnails,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is not installed")


def _make_source(path: Path, width: int, height: int, seconds: int = 4) -> Path:
    """A high-detail clip, so a JPEG of a frame is a realistic size."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", f"mandelbrot=size={width}x{height}:rate=10",
            "-t", str(seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
            "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _probe_size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "json",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    stream = json.loads(out.stdout)["streams"][0]
    return stream["width"], stream["height"]


def test_thumbnail_command_scales_and_seeks_before_input():
    args = build_thumbnail_command(Path("/src.mp4"), 12.5, Path("/out.jpg"))
    assert args.index("-ss") < args.index("-i"), "seek must be a fast seek"
    assert args[args.index("-ss") + 1] == "12.5"
    assert f"scale='min({THUMB_WIDTH},iw)':-2" in args
    assert "-an" in args
    assert args.count("-i") == 1


@needs_ffmpeg
def test_thumbnail_is_capped_at_thumb_width(tmp_path):
    source = _make_source(tmp_path / "src.mp4", 1920, 1080)
    out = tmp_path / "thumbs" / "scene_000.jpg"

    extract_scene_thumbnail(source, 2.0, out)

    width, height = _probe_size(out)
    assert width == THUMB_WIDTH
    # -2 keeps the aspect ratio and rounds to an even height, which 4:2:0
    # chroma requires.
    assert height == 270
    assert height % 2 == 0


@needs_ffmpeg
def test_thumbnail_is_a_fraction_of_the_full_resolution_one(tmp_path):
    """The size claim, measured rather than asserted from the argv."""
    source = _make_source(tmp_path / "src.mp4", 1920, 1080)

    full = tmp_path / "full.jpg"
    subprocess.run(
        [
            "ffmpeg", "-y", "-ss", "2.0", "-i", str(source),
            "-frames:v", "1", "-q:v", "2", str(full),
        ],
        check=True,
        capture_output=True,
    )

    small = tmp_path / "small.jpg"
    extract_scene_thumbnail(source, 2.0, small)

    assert small.stat().st_size * 8 < full.stat().st_size


@needs_ffmpeg
def test_a_source_narrower_than_the_cap_is_not_blown_up(tmp_path):
    source = _make_source(tmp_path / "small.mp4", 320, 240)
    out = tmp_path / "thumb.jpg"

    extract_scene_thumbnail(source, 1.0, out)

    assert _probe_size(out) == (320, 240)


def test_extract_creates_the_parent_directory(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "app.services.scene_detector.subprocess.run",
        lambda args, **kw: calls.append(args),
    )
    out = tmp_path / "deep" / "nested" / "thumb.jpg"

    extract_scene_thumbnail(tmp_path / "src.mp4", 1.0, out)

    assert out.parent.exists()
    assert calls


class _RecordingStorage:
    def __init__(self):
        self.keys: list[str] = []

    def upload(self, local_path, key):
        self.keys.append(key)

    def download(self, key, local_path):
        return None


def _scenes(count: int) -> list[dict]:
    return [
        {
            "index": i,
            "start_time": float(i * 10),
            "end_time": float(i * 10 + 10),
            "duration": 10.0,
        }
        for i in range(count)
    ]


@pytest.mark.asyncio
async def test_thumbnails_are_cut_several_at_a_time(tmp_path):
    """The fan-out is the wall-clock half of the fix, so pin that it fans out."""
    in_flight = 0
    peak = 0

    async def run_in_thread(func, *args):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        try:
            await asyncio.sleep(0.02)
            Path(args[2]).write_bytes(b"jpeg")
        finally:
            in_flight -= 1

    storage = _RecordingStorage()
    await write_scene_thumbnails(
        tmp_path / "src.mp4",
        _scenes(12),
        tmp_path / "scenes",
        "job-1",
        run_in_thread=run_in_thread,
        storage=storage,
    )

    assert peak > 1, "thumbnails were still cut one after the other"
    assert peak <= THUMB_CONCURRENCY
    assert len(storage.keys) == 12


@pytest.mark.asyncio
async def test_each_thumbnail_is_stored_under_its_scene_key(tmp_path):
    async def run_in_thread(func, *args):
        Path(args[2]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[2]).write_bytes(b"jpeg")

    storage = _RecordingStorage()
    await write_scene_thumbnails(
        tmp_path / "src.mp4",
        _scenes(3),
        tmp_path / "scenes",
        "job-7",
        run_in_thread=run_in_thread,
        storage=storage,
    )

    assert sorted(storage.keys) == [
        "jobs/job-7/scenes/scene_000.jpg",
        "jobs/job-7/scenes/scene_001.jpg",
        "jobs/job-7/scenes/scene_002.jpg",
    ]
    assert (tmp_path / "scenes" / "scene_001.jpg").exists()


@pytest.mark.asyncio
async def test_a_scene_that_will_not_yield_a_thumbnail_does_not_take_the_rest_down(tmp_path):
    async def run_in_thread(func, *args):
        out = Path(args[2])
        if out.name == "scene_001.jpg":
            raise RuntimeError("ffmpeg said no")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"jpeg")

    storage = _RecordingStorage()
    await write_scene_thumbnails(
        tmp_path / "src.mp4",
        _scenes(4),
        tmp_path / "scenes",
        "job-2",
        run_in_thread=run_in_thread,
        storage=storage,
    )

    assert len(storage.keys) == 3
    assert "jobs/job-2/scenes/scene_001.jpg" not in storage.keys


@pytest.mark.asyncio
async def test_no_scenes_writes_nothing(tmp_path):
    async def run_in_thread(func, *args):
        raise AssertionError("nothing to cut")

    await write_scene_thumbnails(
        tmp_path / "src.mp4",
        [],
        tmp_path / "scenes",
        "job-3",
        run_in_thread=run_in_thread,
        storage=_RecordingStorage(),
    )

    assert not (tmp_path / "scenes").exists()


@pytest.mark.asyncio
async def test_detect_scenes_endpoint_goes_through_the_shared_writer(user_client, monkeypatch):
    """One home for a job's thumbnails: the endpoint must not cut its own."""
    from app.config import settings
    from app.services import scene_detector

    res = await user_client.post("/api/projects", json={"name": "ThumbSeam"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=thumbseam",
        "project_id": project_id, "mode": "scene"})
    job_id = res.json()["job_id"]

    video_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    video_path.parent.mkdir(parents=True, exist_ok=True)
    video_path.write_bytes(b"not really a video")

    monkeypatch.setattr(
        scene_detector, "detect_scenes", lambda *a, **kw: _scenes(2)
    )
    monkeypatch.setattr(
        scene_detector,
        "extract_scene_thumbnail",
        lambda *a: pytest.fail("the endpoint cut its own thumbnail"),
    )

    seen = {}

    async def fake_writer(video, scenes, scenes_dir, jid, **kwargs):
        seen["job_id"] = jid
        seen["scenes"] = scenes

    monkeypatch.setattr(scene_detector, "write_scene_thumbnails", fake_writer)

    res = await user_client.post(f"/api/jobs/{job_id}/detect-scenes", json={})

    assert res.status_code == 200
    assert seen["job_id"] == job_id
    assert len(seen["scenes"]) == 2


@pytest.mark.asyncio
async def test_the_advertised_thumbnail_url_actually_serves_the_thumbnail(user_client, db):
    """A picture nobody can fetch is the most wasteful kind there is."""
    from app.config import settings
    from app.job_repository import update_job

    res = await user_client.post("/api/projects", json={"name": "ThumbServe"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=thumbserve",
        "project_id": project_id, "mode": "scene"})
    job_id = res.json()["job_id"]

    scenes_dir = settings.data_dir / "jobs" / job_id / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    (scenes_dir / "scene_000.jpg").write_bytes(b"\xff\xd8\xff-pretend-jpeg")

    await update_job(db, job_id, scene_data=json.dumps(_scenes(2)))
    await db.commit()

    listed = await user_client.get(f"/api/jobs/{job_id}/scenes")
    assert listed.status_code == 200
    scenes = listed.json()["scenes"]
    assert scenes[1]["thumbnail_url"] is None, "no file, no URL"

    fetched = await user_client.get(scenes[0]["thumbnail_url"])
    assert fetched.status_code == 200
    assert fetched.headers["content-type"] == "image/jpeg"
    assert fetched.content == b"\xff\xd8\xff-pretend-jpeg"


@pytest.mark.asyncio
async def test_a_missing_scene_thumbnail_is_a_404_not_a_crash(user_client):
    res = await user_client.post("/api/projects", json={"name": "ThumbMissing"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=thumbmissing",
        "project_id": project_id, "mode": "scene"})
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}/scenes/7/thumbnail")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_detect_scenes_reads_the_transcript_from_its_file(user_client, monkeypatch):
    """A job's transcript is a file. Asking the record for one took the endpoint down."""
    from app.config import settings
    from app.services import scene_detector

    res = await user_client.post("/api/projects", json={"name": "ThumbDesc"})
    project_id = res.json()["id"]
    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=thumbdesc",
        "project_id": project_id, "mode": "scene"})
    job_id = res.json()["job_id"]

    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"not really a video")
    (job_dir / "transcript.json").write_text(json.dumps({
        "language": "en",
        "duration": 20.0,
        "segments": [
            {"start": 0.0, "end": 9.0, "text": "the first scene speaks", "words": []},
            {"start": 11.0, "end": 19.0, "text": "the second one answers", "words": []},
        ],
    }))

    monkeypatch.setattr(scene_detector, "detect_scenes", lambda *a, **kw: _scenes(2))

    async def fake_writer(*a, **kw):
        return None

    monkeypatch.setattr(scene_detector, "write_scene_thumbnails", fake_writer)

    res = await user_client.post(f"/api/jobs/{job_id}/detect-scenes", json={})

    assert res.status_code == 200
    scenes = res.json()["scenes"]
    assert scenes[0]["description"] == "the first scene speaks"
    assert scenes[1]["description"] == "the second one answers"
