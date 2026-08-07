"""The clip preview must be a streaming rendition, not a copy of the master.

Every other video a render writes is a master: held at a quality target with no
ceiling on bitrate, because something downstream re-encodes it. The preview is
the one file nothing re-encodes - it goes straight to a `<video>` element - so
it is also the only one whose bits per second a browser has to keep up with in
real time. The preview used to be a `shutil.copyfile` of the master, which on
production's NVENC settings meant streaming ~31 Mbit/s where the platform
export of the same footage fit in ~4, and playback stuttered waiting on the
download.

Real ffmpeg runs here rather than an argv assertion, because the bitrate the
muxer actually produces is the thing that matters and an encoder is free to
ignore a flag it dislikes.
"""

import pytest

from app.services import exporter, ffmpeg_utils

# The cap the preset asks for. Real encoders overshoot a little on short
# inputs, where the first GOP is a large fraction of the file, so the assertion
# leaves room rather than pinning an exact figure.
CAP_KBPS = 4000
TOLERANCE = 2.0


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def bitrate_kbps(path) -> float:
    out = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error",
        "-show_entries", "format=bit_rate",
        "-of", "csv=p=0", str(path),
    ])
    return int(out.stdout.decode().strip()) / 1000


def duration_s(path) -> float:
    out = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "csv=p=0", str(path),
    ])
    return float(out.stdout.decode().strip())


@pytest.fixture
def master(tmp_path):
    """A finished clip as the renderer leaves it: vertical, 60fps, and encoded
    to a quality target with no bitrate ceiling - the input the preview is made
    from. `testsrc2` is deliberately noisy so a quality target spends real bits
    on it."""
    out = tmp_path / "clip.mp4"
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=60:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-shortest",
        *ffmpeg_utils.video_encode_args(),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        str(out),
    ])
    return out


def test_master_fixture_really_is_oversized(master):
    """Guard: if the fixture were already within the cap the real assertion
    below would pass without the preview encode doing anything."""
    assert bitrate_kbps(master) > CAP_KBPS * TOLERANCE


def test_preview_is_capped_far_below_the_master(master, tmp_path):
    preview = tmp_path / "clip_preview.mp4"
    exporter.render_preview(master, preview)

    assert bitrate_kbps(preview) < CAP_KBPS * TOLERANCE
    assert bitrate_kbps(preview) < bitrate_kbps(master)


def test_preview_keeps_the_whole_clip(master, tmp_path):
    """A platform export is trimmed to what the platform accepts. A preview cut
    short would read as a clip that rendered wrong."""
    preview = tmp_path / "clip_preview.mp4"
    exporter.render_preview(master, preview)

    assert duration_s(preview) == pytest.approx(duration_s(master), abs=0.2)


def test_preview_keeps_the_clip_resolution(master, tmp_path):
    """Captions are the product. A preview that downscaled them could not
    answer the question people open it to ask."""
    preview = tmp_path / "clip_preview.mp4"
    exporter.render_preview(master, preview)

    out = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0", str(preview),
    ])
    assert out.stdout.decode().strip() == "1080,1920"
