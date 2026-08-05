"""What a clip's poster costs, and what it saves.

A clip card used to have nothing to show until it had loaded the video, and a
browser's answer to that is `preload="metadata"` - which, measured in headless
Chrome over twenty cards, pulled about 6 MB of each clip (122 MB) to draw twenty
stills. Twenty posters come to 0.5 MB, so these pin that
every render cuts one, that it is cut off the video the card actually opens on,
that it reaches the browser as an image, and that a render whose poster will not
cut still produces a clip.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import storage_keys
from app.services.clip_renderer import RenderDeps, RenderRequest, render_clip
from app.services.storage import media_type_for


class _FakeFfmpeg:
    """Every stage of the render, writing a named file where ffmpeg would."""

    def __init__(self, *, thumbnail_fails: bool = False):
        self.calls = []
        self.thumbnail_fails = thumbnail_fails

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path

    def crop_range_to_vertical(self, source, start, end, output):
        self.calls.append(("crop", output))
        return self._touch(output)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self.calls.append(("caption", output_path))
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        self.calls.append(("merge", output))
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self.calls.append(("export", output_path))
        return self._touch(output_path)

    def mix_audio(self, video_path, audio_track_path, output_path, volume, fi, fo):
        self.calls.append(("mix", output_path))
        return self._touch(output_path)

    def apply_overlays(self, video_path, output_path, *args):
        self.calls.append(("overlay", output_path))
        return self._touch(output_path)

    def write_frame_thumbnail(self, video_path, timestamp, output_path, width=480):
        if self.thumbnail_fails:
            raise RuntimeError("ffmpeg said no")
        assert Path(video_path).exists(), f"no video to cut a still from: {video_path}"
        self.calls.append(("thumbnail", Path(video_path).name, timestamp, output_path))
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"jpeg")
        return path


class _FakeStorage:
    def __init__(self):
        self.uploads = []

    def upload(self, local_path, key):
        self.uploads.append(key)

    def download(self, key, local_path):
        return None


async def _run_in_thread(func, *args):
    return func(*args)


def _deps(svc, storage):
    return RenderDeps(
        cropper=svc, captioner=svc, merger=svc,
        audio_mixer=svc, overlay=svc, exporter=svc,
        run_in_thread=_run_in_thread,
        storage_backend_factory=lambda: storage,
        session_maker=None,
        data_dir=Path("/tmp"),
        thumbnailer=svc,
    )


def _request(tmp_path, **overrides):
    base = dict(
        job_id="job1",
        name="clip_001",
        clips_dir=tmp_path,
        source_video=tmp_path / "source.mp4",
        segments=[(0.0, 5.0)],
        platforms=["instagram"],
        transcript=SimpleNamespace(get_words_in_range=lambda s, e: []),
        caption_enabled=True,
    )
    base.update(overrides)
    return RenderRequest(**base)


@pytest.mark.asyncio
async def test_a_render_writes_a_poster_and_names_it(tmp_path):
    svc = _FakeFfmpeg()
    storage = _FakeStorage()

    result = await render_clip(_deps(svc, storage), _request(tmp_path))

    assert (tmp_path / "clip_001_poster.jpg").exists()
    assert result.poster_url == "/api/clips/job1/clip_001_poster.jpg"
    assert storage_keys.clip_poster("job1", "clip_001") in storage.uploads


@pytest.mark.asyncio
async def test_the_poster_is_cut_off_the_clip_s_clean_video(tmp_path):
    """The card opens on the clip's clean view, so that is the video the still
    has to be of - a poster carrying captions over a video that plays none is a
    picture of a different clip."""
    svc = _FakeFfmpeg()

    await render_clip(_deps(svc, _FakeStorage()), _request(tmp_path))

    cut = [c for c in svc.calls if c[0] == "thumbnail"]
    assert len(cut) == 1
    assert cut[0][1] == "clip_001_cropped.mp4"
    assert cut[0][2] == 0.0


@pytest.mark.asyncio
async def test_a_multi_segment_poster_is_cut_off_the_stitched_clean_video(tmp_path):
    """A clip made of several ranges has no single segment that stands for it -
    its clean whole video is the stitch, and that is what the still comes off."""
    svc = _FakeFfmpeg()

    await render_clip(
        _deps(svc, _FakeStorage()),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)]),
    )

    cut = [c for c in svc.calls if c[0] == "thumbnail"]
    assert len(cut) == 1
    assert cut[0][1] == "clip_001_cropped.mp4"


@pytest.mark.asyncio
async def test_a_decorated_clip_s_poster_still_shows_the_clean_video(tmp_path):
    """Music and an intro card change the finished video, not the clean one the
    card opens on, so they do not move the poster."""
    svc = _FakeFfmpeg()

    await render_clip(
        _deps(svc, _FakeStorage()),
        _request(tmp_path, overlay_config={"intro_overlay_id": None}),
    )

    cut = [c for c in svc.calls if c[0] == "thumbnail"]
    assert cut[0][1] == "clip_001_cropped.mp4"


@pytest.mark.asyncio
async def test_a_poster_that_will_not_cut_still_leaves_a_clip(tmp_path):
    """A poster is decoration. A render that cannot cut one has still produced a
    playable, exported clip, and the card falls back to loading the video."""
    svc = _FakeFfmpeg(thumbnail_fails=True)
    storage = _FakeStorage()

    result = await render_clip(_deps(svc, storage), _request(tmp_path))

    assert result.poster_url is None
    assert result.exports and result.exports[0]["platform"] == "instagram"
    assert not any("poster" in key for key in storage.uploads)


def test_the_poster_is_filed_with_the_clip_s_other_files():
    """It has to sit under the clip's own prefix: that is what the delete sweep
    lists, so a poster filed anywhere else would outlive the clip it is of."""
    key = storage_keys.clip_poster("job1", "clip_001")
    assert key == "jobs/job1/clips/clip_001_poster.jpg"
    assert key.startswith(storage_keys.clip_prefix("job1", "clip_001"))


def test_a_stored_file_is_typed_by_its_name():
    """One answer for what an object holds, given once at upload and served back
    by both storage modes - a poster arriving as video/mp4 is a broken picture."""
    assert media_type_for("jobs/j/clips/clip_001_poster.jpg") == "image/jpeg"
    assert media_type_for("jobs/j/clips/clip_001_captioned.mp4") == "video/mp4"
    assert media_type_for("jobs/j/transcript.json") == "application/json"
    assert media_type_for("no-suffix") is None


@pytest.mark.asyncio
async def test_a_poster_is_served_as_a_picture(user_client, db, tmp_path):
    """Local mode used to answer every file under a job's clips directory as
    `video/mp4`, which is the one thing a poster is not."""
    from app.config import settings
    from app.db_models import JobRecord

    db.add(
        JobRecord(id="poster-job", user_id="user-1", source_type="youtube", status="complete")
    )
    await db.commit()

    clips_dir = settings.data_dir / "jobs" / "poster-job" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001_poster.jpg").write_bytes(b"\xff\xd8\xff jpeg bytes")
    (clips_dir / "clip_001_captioned.mp4").write_bytes(b"video bytes")

    poster = await user_client.get("/api/clips/poster-job/clip_001_poster.jpg")
    assert poster.status_code == 200
    assert poster.headers["content-type"].startswith("image/jpeg")

    video = await user_client.get("/api/clips/poster-job/clip_001_captioned.mp4")
    assert video.status_code == 200
    assert video.headers["content-type"].startswith("video/mp4")
