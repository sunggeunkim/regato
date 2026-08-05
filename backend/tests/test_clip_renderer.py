"""Unit tests for the Clip-rendering module.

The rendering module owns the cut-and-crop→[caption]→[merge]→export sequence.
These exercise it through fake services (no ffmpeg), asserting which services are
called, the produced export records, the final video chosen, and storage uploads.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.clip_renderer import (
    RenderDeps,
    RenderRequest,
    export_video,
    render_clip,
)


class _FakeFfmpeg:
    """cropper / captioner / merger / exporter stand-in."""

    def __init__(self, name):
        self.name = name
        self.calls = []

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.name.encode())
        return path

    def crop_range_to_vertical(self, source, start, end, output):
        self.calls.append(("crop", source, start, end, output))
        return self._touch(output)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self.calls.append(("caption", video_path, len(words), output_path))
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        self.calls.append(("merge", list(paths), output, transition))
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self.calls.append(("export", input_path, platform, output_path, max_duration))
        return self._touch(output_path)

    def mix_audio(self, video_path, audio_track_path, output_path, volume, fade_in, fade_out):
        self.calls.append(("mix", video_path, audio_track_path, output_path, volume))
        return self._touch(output_path)

    def apply_overlays(
        self, video_path, output_path, intro_path, intro_media, intro_dur,
        outro_path, outro_media, outro_dur,
    ):
        self.calls.append(("overlay", video_path, output_path, intro_path, outro_path))
        return self._touch(output_path)

    def write_frame_thumbnail(self, video_path, timestamp, output_path, width=480):
        # ffmpeg cannot cut a still out of a file that is not there, so neither
        # can this - a stub that is easier to satisfy than the tool it stands in
        # for passes code the tool would reject.
        assert Path(video_path).exists(), f"no video to cut a still from: {video_path}"
        self.calls.append(("thumbnail", video_path, timestamp, output_path))
        return self._touch(output_path)


class _FakeStorage:
    def __init__(self):
        self.uploads = []

    def upload(self, local_path, key):
        self.uploads.append((Path(local_path).name, key))

    def download(self, key, local_path):
        # Local mode downloads nothing: the file is already at its canonical path.
        return None


class _FakeSessionMaker:
    """Stands in for the session factory, answering every lookup with one row."""

    def __init__(self, row):
        self._row = row

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, statement):
        return SimpleNamespace(scalar_one_or_none=lambda: self._row)


async def _run_in_thread(func, *args):
    return func(*args)


def _deps(svc, storage, *, session_maker=None, data_dir=Path("/tmp")):
    return RenderDeps(
        cropper=svc, captioner=svc, merger=svc,
        audio_mixer=svc, overlay=svc, exporter=svc,
        run_in_thread=_run_in_thread,
        storage_backend_factory=lambda: storage,
        session_maker=session_maker,
        data_dir=data_dir,
        thumbnailer=svc,
    )


def _request(tmp_path, **overrides):
    base = dict(
        job_id="job1",
        name="clip_001",
        clips_dir=tmp_path,
        source_video=tmp_path / "source.mp4",
        segments=[(0.0, 5.0)],
        platforms=["instagram", "tiktok"],
        transcript=SimpleNamespace(get_words_in_range=lambda s, e: []),
        caption_enabled=True,
        caption_style=None,
        audio_config=None,
        overlay_config=None,
        transition="cut",
        max_export_duration=None,
    )
    base.update(overrides)
    return RenderRequest(**base)


@pytest.mark.asyncio
async def test_render_single_segment_with_caption(tmp_path):
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()
    result = await render_clip(_deps(svc, storage), _request(tmp_path))

    kinds = [c[0] for c in svc.calls]
    assert kinds.count("crop") == 1
    assert kinds.count("caption") == 1
    assert kinds.count("merge") == 0
    assert kinds.count("export") == 2  # two platforms

    assert [e["platform"] for e in result.exports] == ["instagram", "tiktok"]
    assert result.exports[0]["filename"] == "clip_001_instagram.mp4"
    assert result.exports[0]["download_url"] == "/api/clips/job1/clip_001_instagram.mp4"
    assert result.final_video.name == "clip_001_captioned.mp4"
    # cropped + captioned + two exports uploaded
    keys = [k for _, k in storage.uploads]
    assert any("cropped" in k for k in keys)
    assert sum(1 for k in keys if "instagram" in k or "tiktok" in k) == 2


@pytest.mark.asyncio
async def test_render_multi_segment_merges(tmp_path):
    svc = _FakeFfmpeg("svc")
    result = await render_clip(
        _deps(svc, _FakeStorage()),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)], transition="crossfade"),
    )
    kinds = [c[0] for c in svc.calls]
    assert kinds.count("crop") == 2
    assert kinds.count("caption") == 2
    # Two stitches: the crops into the clip's uncaptioned video, and the
    # captioned segments into the final one.
    assert kinds.count("merge") == 2
    # The second stitch wrote the clip's body under a working name, and the body
    # is that file renamed rather than copied - so this is where it ends up.
    assert result.final_video.name == "clip_001_captioned.mp4"


@pytest.mark.asyncio
async def test_edit_base_is_cut_even_when_the_clip_crossfades(tmp_path):
    """A crossfade eats fade time at every join, so a crossfaded edit base would
    run shorter than the sum of its segments - the timeline a caption burn
    rebases words onto later. The base is stitched with a plain cut so those
    timings hold; only the final video gets the clip's transition."""
    svc = _FakeFfmpeg("svc")
    result = await render_clip(
        _deps(svc, _FakeStorage()),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)], transition="crossfade"),
    )

    merges = {c[2]: c[3] for c in svc.calls if c[0] == "merge"}
    assert merges[result.edit_base] == "cut"
    # The other stitch - the one that becomes the clip's body - carries the
    # transition the clip asked for.
    body_stitch = next(out for out in merges if out != result.edit_base)
    assert merges[body_stitch] == "crossfade"


@pytest.mark.asyncio
async def test_a_crossfade_clip_keeps_its_crossfade_with_captions_off(tmp_path):
    """The edit base is cut for the caption path's sake, but that must not cost
    the viewer the transition the clip asked for. With captions off there are no
    captioned segments to stitch, so the crops are stitched a second time - once
    cut for the base, once crossfaded for the video people watch."""
    svc = _FakeFfmpeg("svc")
    result = await render_clip(
        _deps(svc, _FakeStorage()),
        _request(
            tmp_path,
            segments=[(0.0, 5.0), (10.0, 15.0)],
            transition="crossfade",
            caption_enabled=False,
        ),
    )

    assert [c[0] for c in svc.calls].count("caption") == 0
    assert result.final_video.name == "clip_001_captioned.mp4"
    merges = {c[2]: c[3] for c in svc.calls if c[0] == "merge"}
    assert merges[result.edit_base] == "cut"
    body_stitch = next(out for out in merges if out != result.edit_base)
    assert merges[body_stitch] == "crossfade"


@pytest.mark.asyncio
async def test_a_cut_clip_with_captions_off_stitches_only_once(tmp_path):
    """The one case where the two jobs coincide: nothing to burn and nothing to
    fade, so the edit base already is the finished video."""
    svc = _FakeFfmpeg("svc")
    result = await render_clip(
        _deps(svc, _FakeStorage()),
        _request(
            tmp_path,
            segments=[(0.0, 5.0), (10.0, 15.0)],
            transition="cut",
            caption_enabled=False,
        ),
    )

    assert [c[0] for c in svc.calls].count("merge") == 1
    assert result.final_video == result.edit_base


@pytest.mark.asyncio
async def test_multi_segment_render_produces_one_uncaptioned_video(tmp_path):
    """Editing a clip later needs its whole video without captions, and for a
    multi-segment clip that only exists if the render stitches the crops."""
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()
    result = await render_clip(
        _deps(svc, storage),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)]),
    )

    assert result.edit_base.name == "clip_001_cropped.mp4"
    assert result.edit_base.exists()
    # It is the crops stitched together, not one segment's crop.
    clean_merge = next(
        c for c in svc.calls if c[0] == "merge" and c[2] == result.edit_base
    )
    assert [Path(p).name for p in clean_merge[1]] == [
        "clip_001_seg00_cropped.mp4",
        "clip_001_seg01_cropped.mp4",
    ]
    assert ("clip_001_cropped.mp4", "jobs/job1/clips/clip_001_cropped.mp4") in storage.uploads


@pytest.mark.asyncio
async def test_render_caption_disabled_skips_caption(tmp_path):
    svc = _FakeFfmpeg("svc")
    result = await render_clip(
        _deps(svc, _FakeStorage()), _request(tmp_path, caption_enabled=False)
    )
    kinds = [c[0] for c in svc.calls]
    assert kinds.count("caption") == 0
    assert result.final_video.name == "clip_001_cropped.mp4"


@pytest.mark.asyncio
async def test_a_re_render_clears_the_previous_render_intermediates(tmp_path):
    """A clip re-rendered into fewer segments must not leave the extra ones
    behind. A leftover from a shape the clip no longer has is only ever a thing
    for some later step to mistake for part of this clip."""
    svc = _FakeFfmpeg("svc")
    # What a previous three-segment render of this clip left in the directory.
    for seg in ("seg00", "seg01", "seg02"):
        for kind in ("raw", "cropped", "captioned"):
            (tmp_path / f"clip_001_{seg}_{kind}.mp4").write_bytes(b"old")
    (tmp_path / "clip_001_merged.mp4").write_bytes(b"old")
    # A version a user saved from that render, and another clip's files.
    (tmp_path / "clip_001_captioned_my_cut.mp4").write_bytes(b"keep")
    (tmp_path / "clip_002_seg02_cropped.mp4").write_bytes(b"keep")

    await render_clip(
        _deps(svc, _FakeStorage()),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)]),
    )

    assert not (tmp_path / "clip_001_seg02_cropped.mp4").exists()
    assert not (tmp_path / "clip_001_seg02_raw.mp4").exists()
    assert not (tmp_path / "clip_001_seg02_captioned.mp4").exists()
    assert (tmp_path / "clip_001_captioned_my_cut.mp4").read_bytes() == b"keep"
    assert (tmp_path / "clip_002_seg02_cropped.mp4").read_bytes() == b"keep"


@pytest.mark.asyncio
async def test_a_finished_render_leaves_no_working_files(tmp_path):
    """The segment crops and burns, the stitch of them and the mix are read once
    each and dead the moment they have been. Nothing uploads them, no record
    names them and no route reaches them, so leaving them behind is a second
    copy of the clip - measured on a three-segment story clip with a music bed,
    24.76 MB beside the 25.06 MB the render meant to keep."""
    svc = _FakeFfmpeg("svc")
    track = SimpleNamespace(project_id="proj1", filename="bed.mp3")
    track_path = tmp_path / "projects" / "proj1" / "audio" / "bed.mp3"
    track_path.parent.mkdir(parents=True, exist_ok=True)
    track_path.write_bytes(b"music")

    result = await render_clip(
        _deps(svc, _FakeStorage(), session_maker=_FakeSessionMaker(track), data_dir=tmp_path),
        _request(
            tmp_path,
            segments=[(0.0, 5.0), (10.0, 15.0), (20.0, 25.0)],
            audio_config={"audio_track_id": "track-1"},
        ),
    )

    left = sorted(p.name for p in tmp_path.iterdir() if p.is_file())
    assert left == [
        "clip_001_captioned.mp4",
        "clip_001_cropped.mp4",
        "clip_001_instagram.mp4",
        "clip_001_poster.jpg",
        "clip_001_preview.mp4",
        "clip_001_tiktok.mp4",
    ]
    assert result.preview_url == "/api/clips/job1/clip_001_preview.mp4"


def test_the_working_file_sweep_spares_what_the_clip_is_made_of(tmp_path):
    """What a sweep may take is what the render itself wrote to get here. The
    clip's own files, its exports and any version a user saved are not that, and
    a sweep that took them would take the clip."""
    from app.services.clip_renderer import _clear_working_files

    doomed = [
        "clip_001_raw.mp4",
        "clip_001_merged.mp4",
        "clip_001_mixed.mp4",
        "clip_001_overlaid.mp4",
        "clip_001_captioned.ass",
        "clip_001_seg00_cropped.mp4",
        "clip_001_seg00_captioned.mp4",
        "clip_001_seg00_captioned.ass",
    ]
    spared = [
        "clip_001_cropped.mp4",
        "clip_001_captioned.mp4",
        "clip_001_preview.mp4",
        "clip_001_poster.jpg",
        "clip_001_instagram.mp4",
        "clip_001_clean_my_cut.mp4",
        "clip_001_captioned_my_cut.mp4",
        "clip_001_transcript.json",
        # Another clip of the same job, whose name merely starts the same way.
        "clip_0010_merged.mp4",
        "clip_002_seg00_cropped.mp4",
    ]
    for name in doomed + spared:
        (tmp_path / name).write_bytes(b"x")

    _clear_working_files(tmp_path, "clip_001")

    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(spared)


@pytest.mark.asyncio
async def test_the_decorated_preview_is_a_rename_rather_than_a_copy(tmp_path):
    """Whatever decorated the clip last wrote the preview's bytes under a working
    name, so the preview is that file moved. Copying it wrote the finished video
    to disk a second time and left the working copy beside it for good."""
    svc = _FakeFfmpeg("svc")
    track = SimpleNamespace(project_id="proj1", filename="bed.mp3")
    track_path = tmp_path / "projects" / "proj1" / "audio" / "bed.mp3"
    track_path.parent.mkdir(parents=True, exist_ok=True)
    track_path.write_bytes(b"music")

    copies = []
    import app.services.clip_renderer as renderer

    original = renderer.copy_in_thread

    async def _recording_copy(src, dst):
        copies.append((Path(src).name, Path(dst).name))
        return await original(src, dst)

    renderer.copy_in_thread = _recording_copy
    try:
        result = await render_clip(
            _deps(svc, _FakeStorage(), session_maker=_FakeSessionMaker(track), data_dir=tmp_path),
            _request(tmp_path, audio_config={"audio_track_id": "track-1"}),
        )
    finally:
        renderer.copy_in_thread = original

    assert copies == []
    assert not (tmp_path / "clip_001_mixed.mp4").exists()
    assert (tmp_path / "clip_001_preview.mp4").read_bytes() == b"svc"
    assert result.final_video.name == "clip_001_preview.mp4"


@pytest.mark.asyncio
async def test_render_emits_steps(tmp_path):
    svc = _FakeFfmpeg("svc")
    steps = []

    async def on_step(step, message):
        steps.append(step)

    await render_clip(_deps(svc, _FakeStorage()), _request(tmp_path), on_step=on_step)
    assert "crop" in steps
    assert "caption" in steps
    assert "export" in steps


@pytest.mark.asyncio
async def test_the_preview_object_carries_the_mixed_video(tmp_path):
    """With remote storage there is no local file to serve, so the preview a
    viewer gets is whatever was uploaded under the preview key. Uploading the
    pre-mix render would leave remote previews silent while local ones play the
    music."""
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()
    track = SimpleNamespace(project_id="proj1", filename="bed.mp3")
    track_path = tmp_path / "projects" / "proj1" / "audio" / "bed.mp3"
    track_path.parent.mkdir(parents=True, exist_ok=True)
    track_path.write_bytes(b"music")

    result = await render_clip(
        _deps(svc, storage, session_maker=_FakeSessionMaker(track), data_dir=tmp_path),
        _request(tmp_path, audio_config={"audio_track_id": "track-1", "volume": 0.2}),
    )

    assert result.final_video.name == "clip_001_preview.mp4"
    assert (
        "clip_001_preview.mp4",
        "jobs/job1/clips/clip_001_preview.mp4",
    ) in storage.uploads
    assert (tmp_path / "clip_001_preview.mp4").read_bytes() == b"svc"
    assert result.preview_url == "/api/clips/job1/clip_001_preview.mp4"
    # And the clip's body, which a compilation stitches, stays undecorated.
    assert (
        "clip_001_captioned.mp4",
        "jobs/job1/clips/clip_001_captioned.mp4",
    ) in storage.uploads


@pytest.mark.asyncio
async def test_an_intro_gives_the_clip_a_preview_of_its_own(tmp_path):
    """The other decoration: a clip carrying an intro card is not its body, so
    the preview is still a file the render writes and uploads."""
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()
    intro = SimpleNamespace(
        project_id="proj1", filename="intro.mp4", media_type="video", duration=2.0
    )
    intro_path = tmp_path / "projects" / "proj1" / "overlays" / "intro.mp4"
    intro_path.parent.mkdir(parents=True, exist_ok=True)
    intro_path.write_bytes(b"intro")

    result = await render_clip(
        _deps(svc, storage, session_maker=_FakeSessionMaker(intro), data_dir=tmp_path),
        _request(tmp_path, overlay_config={"intro_overlay_id": "ov-1"}),
    )

    assert result.final_video.name == "clip_001_preview.mp4"
    assert result.preview_url == "/api/clips/job1/clip_001_preview.mp4"
    assert (
        "clip_001_preview.mp4",
        "jobs/job1/clips/clip_001_preview.mp4",
    ) in storage.uploads


@pytest.mark.asyncio
async def test_a_clip_with_nothing_to_decorate_previews_its_body(tmp_path):
    """No music and no intro means the finished clip is the body, so a preview
    file would be the same video written to disk a second time and uploaded a
    second time - per clip, for bytes nothing can tell apart from the ones
    beside them. The record names the body instead."""
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()

    result = await render_clip(_deps(svc, storage), _request(tmp_path))

    assert result.preview_url == "/api/clips/job1/clip_001_captioned.mp4"
    assert not (tmp_path / "clip_001_preview.mp4").exists()
    assert not any("preview" in k for _, k in storage.uploads)
    # The whole render: the edit base, the body and one export per platform.
    assert [k for _, k in storage.uploads] == [
        "jobs/job1/clips/clip_001_cropped.mp4",
        "jobs/job1/clips/clip_001_poster.jpg",
        "jobs/job1/clips/clip_001_captioned.mp4",
        "jobs/job1/clips/clip_001_instagram.mp4",
        "jobs/job1/clips/clip_001_tiktok.mp4",
    ]


@pytest.mark.asyncio
async def test_a_multi_segment_clip_with_nothing_to_decorate_previews_its_body(tmp_path):
    """Same rule where the finished video is a stitch rather than one segment:
    the body already holds it, so nothing is copied to a preview name."""
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()

    result = await render_clip(
        _deps(svc, storage),
        _request(tmp_path, segments=[(0.0, 5.0), (10.0, 15.0)], transition="crossfade"),
    )

    assert result.final_video.name == "clip_001_captioned.mp4"
    assert result.preview_url == "/api/clips/job1/clip_001_captioned.mp4"
    assert not (tmp_path / "clip_001_preview.mp4").exists()
    assert not any("preview" in k for _, k in storage.uploads)
    # And the body is the stitched video, which is what that URL now serves.
    assert (tmp_path / "clip_001_captioned.mp4").exists()


@pytest.mark.asyncio
async def test_export_video_tail(tmp_path):
    svc = _FakeFfmpeg("svc")
    storage = _FakeStorage()
    final = tmp_path / "merged.mp4"
    final.write_bytes(b"x")
    exports = await export_video(
        _deps(svc, storage),
        job_id="job9",
        name="merged",
        clips_dir=tmp_path,
        source_video=final,
        platforms=["youtube"],
    )
    assert len(exports) == 1
    assert exports[0]["platform"] == "youtube"
    assert exports[0]["filename"] == "merged_youtube.mp4"
    assert [c[0] for c in svc.calls] == ["export"]
