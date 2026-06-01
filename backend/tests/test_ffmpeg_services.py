"""Unit tests for the extractor / cropper / merger command builders.

The argv (and filter graphs) are the test surface — asserted with no ffmpeg
binary present, encoder pinned to libx264 for determinism.
"""

import pytest

from app.services import cropper, extractor, ffmpeg_utils, merger


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _val(argv, flag):
    return argv[argv.index(flag) + 1]


# --- extractor ---------------------------------------------------------------

def test_build_extract_command_padding_and_duration():
    argv = extractor.build_extract_command("src.mp4", 10.0, 20.0, "out.mp4", padding=0.5)
    # actual_start = 10 - 0.5 = 9.5 ; duration = (20 + 0.5) - 9.5 = 11.0
    assert _val(argv, "-ss") == "9.5"
    assert _val(argv, "-i") == "src.mp4"
    assert _val(argv, "-t") == "11.0"
    assert argv[-1] == "out.mp4"
    assert _val(argv, "-c:a") == "aac"
    assert "make_zero" in argv


def test_build_extract_command_clamps_start_to_zero():
    argv = extractor.build_extract_command("src.mp4", 0.2, 5.0, "out.mp4", padding=0.5)
    # actual_start clamped to 0 ; duration = (5 + 0.5) - 0 = 5.5
    assert _val(argv, "-ss") == "0"
    assert _val(argv, "-t") == "5.5"


# --- cropper -----------------------------------------------------------------

def test_build_crop_command_filter():
    argv = cropper.build_crop_command("in.mp4", "out.mp4", crop_w=608, height=1080, x_offset=100)
    assert _val(argv, "-vf") == "crop=608:1080:100:0,scale=1080:1920:flags=lanczos"
    assert _val(argv, "-c:a") == "copy"
    assert argv[-1] == "out.mp4"


# --- merger ------------------------------------------------------------------

def test_build_concat_command_filter_complex():
    argv = merger.build_concat_command(["a.mp4", "b.mp4", "c.mp4"], "out.mp4")
    fc = _val(argv, "-filter_complex")
    assert fc == "[0:v][0:a][1:v][1:a][2:v][2:a]concat=n=3:v=1:a=1[outv][outa]"
    # each clip is an input
    assert argv.count("-i") == 3
    assert "[outv]" in argv and "[outa]" in argv


def test_build_crossfade_pair_command():
    argv = merger.build_crossfade_pair_command(
        "a.mp4", "b.mp4", "out.mp4", fade_duration=0.5, offset=4.5
    )
    fc = _val(argv, "-filter_complex")
    assert "xfade=transition=fade:duration=0.5:offset=4.5" in fc
    assert "acrossfade=d=0.5" in fc
    assert _val(argv, "-movflags") == "+faststart"
