"""Every MP4 the browser streams must have its moov atom before mdat.

The clip preview is served straight to a `<video>` element. When moov sits at
the end of the file, the player cannot know the duration until it has fetched
the whole thing, so a long clip shows as 0:00 - indistinguishable from a
zero-length video. Exporter and merger already pass `-movflags +faststart`;
these tests pin the same property on every other stage whose output can end up
being the previewed file (cropped / captioned / mixed / overlaid).

Real ffmpeg runs on tiny generated inputs, because the box order is the thing
that actually matters and an argv assertion alone would not catch a muxer that
ignored the flag.
"""

import struct

import pytest

from app.services import audio_mixer, captioner, cropper, exporter, ffmpeg_utils, overlay
from app.models import Word


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def top_level_boxes(path) -> list[str]:
    """Return the MP4 top-level box types in file order."""
    boxes = []
    total = path.stat().st_size
    with open(path, "rb") as f:
        offset = 0
        while offset < total:
            f.seek(offset)
            header = f.read(8)
            if len(header) < 8:
                break
            size = struct.unpack(">I", header[:4])[0]
            box_type = header[4:8].decode("latin1")
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
            if size == 0:
                break
            boxes.append(box_type)
            offset += size
    return boxes


def assert_faststart(path):
    boxes = top_level_boxes(path)
    assert "moov" in boxes, f"no moov box in {path.name}: {boxes}"
    assert "mdat" in boxes, f"no mdat box in {path.name}: {boxes}"
    assert boxes.index("moov") < boxes.index("mdat"), (
        f"{path.name} is not faststart - moov comes after mdat: {boxes}"
    )


@pytest.fixture
def source_video(tmp_path):
    """A 1-second 128x128 clip with a silent audio track."""
    out = tmp_path / "source.mp4"
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "testsrc=size=128x128:rate=30:duration=1",
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        str(out),
    ])
    return out


@pytest.fixture
def audio_track(tmp_path):
    out = tmp_path / "music.m4a"
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:a", "aac",
        str(out),
    ])
    return out


@pytest.fixture
def intro_image(tmp_path):
    out = tmp_path / "intro.png"
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "color=c=red:size=128x128:duration=1",
        "-frames:v", "1",
        str(out),
    ])
    return out


def test_source_fixture_is_not_faststart(source_video):
    """Guard: the fixture must not accidentally satisfy the property itself,
    otherwise the tests below would pass for the wrong reason."""
    boxes = top_level_boxes(source_video)
    assert boxes.index("moov") > boxes.index("mdat")


def test_cropped_output_is_faststart(source_video, tmp_path):
    out = tmp_path / "cropped.mp4"
    ffmpeg_utils.run_ffmpeg(
        cropper.build_crop_command(
            source_video, out, crop_w=72, height=128, x_offset=28
        )
    )
    assert_faststart(out)


def test_captioned_output_is_faststart(source_video, tmp_path):
    out = tmp_path / "captioned.mp4"
    words = [Word(start=0.0, end=0.5, text="hello", probability=0.99)]
    captioner.burn_captions(source_video, words, out)
    assert_faststart(out)


def test_captioner_passthrough_output_is_faststart(source_video, tmp_path):
    """With no words the captioner stream-copies instead of burning; that
    output is still what gets previewed."""
    out = tmp_path / "captioned.mp4"
    captioner.burn_captions(source_video, [], out)
    assert_faststart(out)


def test_mixed_output_is_faststart(source_video, audio_track, tmp_path):
    out = tmp_path / "mixed.mp4"
    audio_mixer.mix_audio(source_video, audio_track, out, 0.15, 0.1, 0.1)
    assert_faststart(out)


def test_overlaid_output_is_faststart(source_video, intro_image, tmp_path):
    out = tmp_path / "overlaid.mp4"
    overlay.apply_overlays(
        source_video, out, intro_image, "image", 1.0, None, None, 0.0
    )
    assert_faststart(out)


def test_overlay_without_overlays_is_faststart(source_video, tmp_path):
    """With neither intro nor outro there is nothing to concat, so the
    re-encoded main video is renamed to the output and previewed as-is."""
    out = tmp_path / "overlaid.mp4"
    overlay.apply_overlays(source_video, out)
    assert_faststart(out)


def test_preview_rendition_is_faststart(source_video, tmp_path):
    """The preview is no longer a copy of a stage's output but an encode of its
    own, so it needs the property proven on itself rather than inherited from
    whichever stage happened to run last."""
    out = tmp_path / "clip_preview.mp4"
    exporter.render_preview(source_video, out)
    assert_faststart(out)
