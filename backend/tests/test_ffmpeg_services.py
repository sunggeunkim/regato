"""Unit tests for the cropper / merger command builders.

The argv (and filter graphs) are the test surface — asserted with no ffmpeg
binary present, encoder pinned to libx264 for determinism.
"""

import pytest

from app.services import cropper, ffmpeg_utils, merger


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _val(argv, flag):
    return argv[argv.index(flag) + 1]


# --- cropper -----------------------------------------------------------------

def _crop(input_path="in.mp4", output="out.mp4", *, crop_w=608, height=1080,
          x_offset=100, start=0.0, duration=5.0):
    return cropper.build_crop_command(
        input_path, output, crop_w=crop_w, height=height, x_offset=x_offset,
        start=start, duration=duration,
    )


def test_build_crop_command_filter():
    argv = _crop()
    assert _val(argv, "-vf") == "crop=608:1080:100:0,scale=1080:1920:flags=lanczos"
    assert _val(argv, "-c:a") == "aac"
    assert argv[-1] == "out.mp4"


def test_build_crop_command_cuts_exactly_the_requested_range():
    """The cut is what was asked for. Extra footage either side used to soften
    boundaries, but on a clip stitched from several ranges it reinstated the
    material between them - a second of it at every join."""
    argv = _crop(input_path="src.mp4", start=10.0, duration=10.0)
    assert _val(argv, "-ss") == "10.0"
    assert _val(argv, "-i") == "src.mp4"
    assert _val(argv, "-t") == "10.0"
    assert "make_zero" in argv
    # The seek goes before the input or ffmpeg decodes everything up to it.
    assert argv.index("-ss") < argv.index("-i")


def test_the_cut_and_the_crop_are_one_ffmpeg_command():
    """One command means one decode and one encode of the range. Cutting to an
    intermediate at source resolution and cropping that back down was two of
    each, plus a whole copy of the range on disk."""
    argv = _crop()
    assert argv.count("-i") == 1
    assert "-vf" in argv and "-ss" in argv


def test_adjacent_ranges_do_not_overlap():
    """Two ranges meeting at a boundary must not both contain that moment, or
    the stitched clip stutters across the join."""
    first = _crop(output="a.mp4", start=0.0, duration=5.0)
    second = _crop(output="b.mp4", start=5.0, duration=5.0)

    first_end = float(_val(first, "-ss")) + float(_val(first, "-t"))
    assert first_end == float(_val(second, "-ss")) == 5.0


# --- merger ------------------------------------------------------------------

def test_build_concat_command_filter_complex():
    argv = merger.build_concat_command(["a.mp4", "b.mp4", "c.mp4"], "out.mp4")
    fc = _val(argv, "-filter_complex")
    assert fc == "[0:v][0:a][1:v][1:a][2:v][2:a]concat=n=3:v=1:a=1[outv][outa]"
    # each clip is an input
    assert argv.count("-i") == 3
    assert "[outv]" in argv and "[outa]" in argv


def test_build_crossfade_command_two_clips():
    argv = merger.build_crossfade_command(
        ["a.mp4", "b.mp4"], [5.0, 5.0], "out.mp4", fade_duration=0.5
    )
    fc = _val(argv, "-filter_complex")
    assert "[0:v][1:v]xfade=transition=fade:duration=0.5:offset=4.5[outv]" in fc
    assert "[0:a][1:a]acrossfade=d=0.5[outa]" in fc
    assert _val(argv, "-movflags") == "+faststart"


def test_build_crossfade_command_chains_every_clip_into_one_pass():
    """Three clips means one ffmpeg run with three inputs, not two runs that
    re-encode the growing intermediate."""
    argv = merger.build_crossfade_command(
        ["a.mp4", "b.mp4", "c.mp4"], [5.0, 5.0, 5.0], "out.mp4", fade_duration=0.5
    )
    assert argv.count("-i") == 3
    fc = _val(argv, "-filter_complex")
    # Each join folds the next clip into the previous join's output.
    assert "[0:v][1:v]xfade=transition=fade:duration=0.5:offset=4.5[v1]" in fc
    assert "[v1][2:v]xfade=transition=fade:duration=0.5:offset=9.0[outv]" in fc
    assert "[0:a][1:a]acrossfade=d=0.5[a1]" in fc
    assert "[a1][2:a]acrossfade=d=0.5[outa]" in fc


def test_crossfade_offsets_account_for_the_time_each_fade_eats():
    """A fade overlaps the two clips it joins, so every join after the first sits
    earlier than the plain sum of the durations before it."""
    argv = merger.build_crossfade_command(
        ["a.mp4", "b.mp4", "c.mp4", "d.mp4"], [10.0, 4.0, 6.0, 3.0], "out.mp4", 1.0
    )
    fc = _val(argv, "-filter_complex")
    assert "offset=9.0[v1]" in fc          # 10 - 1
    assert "offset=12.0[v2]" in fc         # 9 + 4 - 1
    assert "offset=17.0[outv]" in fc       # 12 + 6 - 1


def test_crossfade_offset_never_goes_negative():
    """A clip shorter than the fade cannot start its fade before it starts."""
    argv = merger.build_crossfade_command(
        ["a.mp4", "b.mp4"], [0.2, 5.0], "out.mp4", fade_duration=0.5
    )
    assert "offset=0.0[outv]" in _val(argv, "-filter_complex")
