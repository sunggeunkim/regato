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

def test_build_extract_command_cuts_exactly_the_requested_range():
    """The cut is what was asked for. Extra footage either side used to soften
    boundaries, but on a clip stitched from several ranges it reinstated the
    material between them - a second of it at every join."""
    argv = extractor.build_extract_command("src.mp4", 10.0, 20.0, "out.mp4")
    assert _val(argv, "-ss") == "10.0"
    assert _val(argv, "-i") == "src.mp4"
    assert _val(argv, "-t") == "10.0"
    assert argv[-1] == "out.mp4"
    assert _val(argv, "-c:a") == "aac"
    assert "make_zero" in argv


def test_adjacent_ranges_do_not_overlap():
    """Two ranges meeting at a boundary must not both contain that moment, or
    the stitched clip stutters across the join."""
    first = extractor.build_extract_command("src.mp4", 0.0, 5.0, "a.mp4")
    second = extractor.build_extract_command("src.mp4", 5.0, 10.0, "b.mp4")

    first_end = float(_val(first, "-ss")) + float(_val(first, "-t"))
    assert first_end == float(_val(second, "-ss")) == 5.0


def test_build_extract_command_handles_a_range_starting_at_zero():
    argv = extractor.build_extract_command("src.mp4", 0.0, 5.0, "out.mp4")
    assert _val(argv, "-ss") == "0.0"
    assert _val(argv, "-t") == "5.0"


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
