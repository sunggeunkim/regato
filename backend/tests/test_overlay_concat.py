"""Intro/outro concatenation joins a clip without re-encoding it.

The concat demuxer stream-copies, which only works when every piece carries the
same codec parameters. The module used to buy that guarantee by re-encoding all
three pieces, which meant a full pass over the whole clip - the long piece, and
the one the stages upstream had already encoded into exactly the shape wanted.
Now the clip's parameters are read off the clip and the short pieces are built
to match, so the clip goes into the concat straight from disk.

These tests run real ffmpeg on tiny generated inputs, because the property that
matters is whether the joined file decodes: an argv assertion cannot tell a
matching sequence header from a mismatched one.
"""

import subprocess

import pytest

from app.services import ffmpeg_utils, overlay


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def make_clip(path, *, seconds=2.0, size="180x320", rate=48000, channels=2):
    """A clip shaped like one this pipeline renders: h264 + AAC, vertical."""
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}",
        "-ac", str(channels), "-shortest",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", str(rate),
        str(path),
    ])
    return path


def make_image(path, size="180x320", colour="red"):
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"color=c={colour}:size={size}",
        "-frames:v", "1", str(path),
    ])
    return path


def duration_of(path) -> float:
    result = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", str(path),
    ])
    return float(result.stdout.decode().strip())


def frame_count(path) -> int:
    result = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path),
    ])
    return int(result.stdout.decode().strip())


def decode_errors(path) -> str:
    """Decode every packet and return whatever ffmpeg complained about.

    A copy-concat of segments whose sequence headers disagree writes a file
    that probes fine and falls apart on playback, so the only honest check is
    to run the whole thing through a decoder.
    """
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"],
        capture_output=True,
    )
    return result.stderr.decode("utf-8", "replace").strip()


@pytest.fixture
def clip(tmp_path):
    return make_clip(tmp_path / "clip.mp4")


@pytest.fixture
def intro_image(tmp_path):
    return make_image(tmp_path / "intro.png")


def test_intro_and_outro_join_without_decode_errors(clip, intro_image, tmp_path):
    outro = make_image(tmp_path / "outro.png", colour="blue")
    out = tmp_path / "overlaid.mp4"

    overlay.apply_overlays(clip, out, intro_image, "image", 1.0, outro, "image", 1.0)

    assert decode_errors(out) == ""
    assert duration_of(out) == pytest.approx(4.0, abs=0.15)
    assert frame_count(out) == 120


def test_main_video_is_not_re_encoded(clip, intro_image, tmp_path, monkeypatch):
    """The clip is handed to the concat as-is; only the intro is encoded.

    Pinned on the argv rather than on timing: no ffmpeg command may name the
    clip as an input and an encoder in the same breath.
    """
    commands = []
    real = ffmpeg_utils.run_ffmpeg
    monkeypatch.setattr(
        overlay, "run_ffmpeg", lambda args, **kw: (commands.append(args), real(args, **kw))[1]
    )

    out = tmp_path / "overlaid.mp4"
    overlay.apply_overlays(clip, out, intro_image, "image", 1.0)

    reencodes_clip = [
        c for c in commands
        if str(clip) in c and any(a.startswith("libx264") or a == "libx264" for a in c)
    ]
    assert reencodes_clip == [], f"clip was re-encoded: {reencodes_clip}"
    assert not (tmp_path / "overlaid_main_prep.mp4").exists()


def test_segments_match_the_clips_own_parameters(tmp_path, intro_image):
    """The intro is built to the clip's spec, not to a hardcoded 1080x1920.

    A 180x320 clip used to be joined with a 1080x1920 intro, which the concat
    copied through without complaint into a file whose two halves disagreed on
    resolution.
    """
    clip = make_clip(tmp_path / "clip.mp4", size="180x320", rate=44100, channels=1)
    out = tmp_path / "overlaid.mp4"

    overlay.apply_overlays(clip, out, intro_image, "image", 1.0)

    spec = overlay.probe_spec(out)
    assert (spec.width, spec.height) == (180, 320)
    assert (spec.sample_rate, spec.channels) == (44100, 1)
    assert decode_errors(out) == ""


def test_clip_without_audio_falls_back_to_re_encoding(tmp_path, intro_image):
    """A clip with no audio track cannot be copy-joined to a segment that has
    one, so it goes through the old re-encode path instead."""
    clip = tmp_path / "silent.mp4"
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=size=180x320:rate=30:duration=2",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
        str(clip),
    ])
    out = tmp_path / "overlaid.mp4"

    overlay.apply_overlays(clip, out, intro_image, "image", 1.0)

    assert duration_of(out) == pytest.approx(3.0, abs=0.15)
    assert decode_errors(out) == ""
    # The intro follows the clip's lead and carries no audio either, because a
    # stream copy joins track for track.
    assert overlay.probe_spec(out).audio_codec is None
    assert not (tmp_path / "overlaid_main_prep.mp4").exists()


def test_no_overlays_leaves_the_clip_untouched(clip, tmp_path):
    """With nothing to join the clip is remuxed, not re-encoded - same frames,
    same bytes of video, just a moov atom the browser can reach first."""
    out = tmp_path / "overlaid.mp4"

    overlay.apply_overlays(clip, out)

    assert frame_count(out) == frame_count(clip)
    assert decode_errors(out) == ""


def test_temp_segments_are_cleaned_up(clip, intro_image, tmp_path):
    out = tmp_path / "overlaid.mp4"
    outro = make_image(tmp_path / "outro.png", colour="blue")

    overlay.apply_overlays(clip, out, intro_image, "image", 1.0, outro, "image", 1.0)

    leftovers = sorted(p.name for p in tmp_path.iterdir() if "_prep" in p.name)
    assert leftovers == []
    assert not out.with_suffix(".txt").exists()


def test_probe_spec_reads_the_bitstream_shape(clip):
    spec = overlay.probe_spec(clip)

    assert spec.video_codec == "h264"
    assert spec.audio_codec == "aac"
    assert (spec.width, spec.height) == (180, 320)
    assert spec.fps == "30"
    assert spec.pix_fmt == "yuv420p"
    assert spec.concat_ready


def test_probe_spec_returns_none_for_a_file_ffprobe_cannot_read(tmp_path):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")

    assert overlay.probe_spec(junk) is None


def test_encode_args_pin_profile_and_level():
    """Profile and level go into the H.264 sequence header, and a copy-concat
    keeps only the first segment's - so the segments have to be built with the
    clip's, not with whatever libx264 would have picked."""
    spec = overlay.MediaSpec(
        width=1080, height=1920, fps="30", pix_fmt="yuv420p",
        video_codec="h264", profile="High", level=40,
    )

    args = spec.encode_args()

    assert args[args.index("-profile:v") + 1] == "high"
    assert args[args.index("-level:v") + 1] == "4.0"
    assert args[args.index("-pix_fmt") + 1] == "yuv420p"


def test_a_clip_that_is_not_h264_is_not_concat_ready():
    spec = overlay.MediaSpec(
        width=1080, height=1920, fps="30", pix_fmt="yuv420p",
        video_codec="vp9", audio_codec="opus",
    )

    assert not spec.concat_ready
