"""Where the 9:16 crop window is placed, and what it costs to find out.

Face detection is the one part of the crop stage that reads the video itself,
so it is also the part that can quietly cost more than the encode it feeds.
Two things keep it cheap and both are pinned here: frames nobody looks at are
never turned into images, and the frames that are looked at are searched on a
shrunk copy. Neither may change the answer, so the placement tests run against
a real video with a face drawn at a known position.
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from app.services import cropper, ffmpeg_utils
from app.services.cropper import crop_range_to_vertical, detect_face_center_x

FACE_X = 1400
FRAME_W = 1920
FRAME_H = 1080


def draw_face(frame, cx, cy, radius):
    """A crude but detectable frontal face: oval, brows, eyes, nose, mouth."""
    cv2.ellipse(frame, (cx, cy), (int(radius * 0.75), radius), 0, 0, 360, (190, 190, 190), -1)
    ex, ey = int(radius * 0.35), int(radius * 0.25)
    for side in (-1, 1):
        cv2.ellipse(
            frame,
            (cx + side * ex, cy - ey),
            (int(radius * 0.18), int(radius * 0.10)),
            0, 0, 360, (40, 40, 40), -1,
        )
        cv2.rectangle(
            frame,
            (cx + side * ex - int(radius * 0.2), cy - ey - int(radius * 0.28)),
            (cx + side * ex + int(radius * 0.2), cy - ey - int(radius * 0.18)),
            (30, 30, 30), -1,
        )
    cv2.rectangle(
        frame,
        (cx - int(radius * 0.06), cy - int(radius * 0.05)),
        (cx + int(radius * 0.06), cy + int(radius * 0.25)),
        (150, 150, 150), -1,
    )
    cv2.rectangle(
        frame,
        (cx - int(radius * 0.3), cy + int(radius * 0.42)),
        (cx + int(radius * 0.3), cy + int(radius * 0.52)),
        (70, 70, 70), -1,
    )
    return frame


def write_video(path, frames, fps=30):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (FRAME_W, FRAME_H))
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


@pytest.fixture
def face_video(tmp_path):
    """Two seconds of a face sitting well right of centre."""
    frame = draw_face(np.full((FRAME_H, FRAME_W, 3), 120, np.uint8), FACE_X, 500, 120)
    return write_video(tmp_path / "face.mp4", [frame.copy() for _ in range(60)])


@pytest.fixture
def blank_video(tmp_path):
    frame = np.full((FRAME_H, FRAME_W, 3), 120, np.uint8)
    return write_video(tmp_path / "blank.mp4", [frame.copy() for _ in range(60)])


@pytest.fixture
def moving_face_video(tmp_path):
    """Four seconds: the face sits left of centre, then jumps right of it."""
    left = draw_face(np.full((FRAME_H, FRAME_W, 3), 120, np.uint8), 400, 500, 120)
    right = draw_face(np.full((FRAME_H, FRAME_W, 3), 120, np.uint8), FACE_X, 500, 120)
    frames = [left.copy() for _ in range(60)] + [right.copy() for _ in range(60)]
    return write_video(tmp_path / "moving.mp4", frames)


def test_detects_the_face_where_it_was_drawn(face_video):
    center = detect_face_center_x(face_video)
    assert center is not None
    assert abs(center - FACE_X) < 30, f"face found at {center}, drawn at {FACE_X}"


def test_shrinking_the_frame_does_not_move_the_answer(face_video):
    """The default search runs on a 640-wide copy. It has to agree with a search
    at full resolution, or the saving would be bought with a worse crop."""
    shrunk = detect_face_center_x(face_video)
    full = detect_face_center_x(face_video, detect_width=0)
    assert full is not None and shrunk is not None
    assert abs(shrunk - full) < 20, f"shrunk said {shrunk}, full resolution said {full}"


def test_no_faces_means_no_answer(blank_video):
    assert detect_face_center_x(blank_video) is None


def test_only_the_clips_own_range_places_its_crop(moving_face_video):
    """The search now reads the whole source rather than a cut-out copy of the
    range, so the range has to bound it. Without that a clip would be cropped
    around a face that is nowhere in it - and the search would decode minutes of
    video to place a window over seconds."""
    first_half = detect_face_center_x(moving_face_video, start=0.0, end=2.0)
    second_half = detect_face_center_x(moving_face_video, start=2.0, end=4.0)

    assert first_half is not None and second_half is not None
    assert abs(first_half - 400) < 30, f"first half found the face at {first_half}"
    assert abs(second_half - FACE_X) < 30, f"second half found the face at {second_half}"


class CountingCapture:
    """Stands in for cv2.VideoCapture and records how each frame was taken."""

    def __init__(self, frame, count):
        self._frame = frame
        self._left = count
        self.reads = 0
        self.grabs = 0
        self.released = False

    def _next(self):
        if self._left == 0:
            return False
        self._left -= 1
        return True

    def read(self):
        self.reads += 1
        return (True, self._frame.copy()) if self._next() else (False, None)

    def grab(self):
        self.grabs += 1
        return self._next()

    def release(self):
        self.released = True


def test_only_sampled_frames_are_decoded(monkeypatch, tmp_path):
    """The frames between samples are grabbed, not read. Reading them would pay
    for a colour conversion and a full-frame copy of an image nobody looks at."""
    capture = CountingCapture(np.full((FRAME_H, FRAME_W, 3), 120, np.uint8), count=90)
    monkeypatch.setattr(cropper.cv2, "VideoCapture", lambda _path: capture)

    detect_face_center_x(tmp_path / "unused.mp4", sample_interval=30)

    # 90 frames at every 30th: frames 0, 30 and 60 are read, the other 87 are
    # grabbed. One extra read finds the end of the stream (frame 90).
    assert capture.reads == 4
    assert capture.grabs == 87
    assert capture.released


def test_cascade_is_loaded_once():
    assert cropper.get_face_cascade() is cropper.get_face_cascade()


def test_a_vertical_source_is_not_searched_for_faces(monkeypatch, tmp_path):
    """A source no wider than the 9:16 window has one possible crop offset, so
    the search would decode the whole clip to arrive at the zero we already have."""
    monkeypatch.setattr(cropper, "get_video_dimensions", lambda _p: (1080, 1920))
    monkeypatch.setattr(
        cropper,
        "face_center_for_range",
        lambda *a, **k: pytest.fail("face detection ran on an already-vertical source"),
    )
    commands = []
    monkeypatch.setattr(cropper, "run_ffmpeg", commands.append)

    crop_range_to_vertical(tmp_path / "in.mp4", 0.0, 5.0, tmp_path / "out.mp4")

    assert "crop=1080:1920:0:0" in " ".join(commands[0])


def test_a_landscape_source_crops_around_the_face(monkeypatch, tmp_path):
    monkeypatch.setattr(cropper, "get_video_dimensions", lambda _p: (FRAME_W, FRAME_H))
    monkeypatch.setattr(cropper, "face_center_for_range", lambda *a, **k: FACE_X)
    commands = []
    monkeypatch.setattr(cropper, "run_ffmpeg", commands.append)

    crop_range_to_vertical(tmp_path / "in.mp4", 0.0, 5.0, tmp_path / "out.mp4")

    crop_w = int(FRAME_H * 9 / 16)
    x_offset = FACE_X - crop_w // 2
    assert f"crop={crop_w}:{FRAME_H}:{x_offset}:0" in " ".join(commands[0])


# ---------- the keyframes are what the search actually reads ----------


def sample_kwargs(**overrides):
    kwargs = {
        "start": 0.0,
        "end": 2.0,
        "source_width": FRAME_W,
        "source_height": FRAME_H,
    }
    kwargs.update(overrides)
    return kwargs


def test_only_keyframes_are_decoded(face_video):
    """The sampler asks the decoder for the keyframes of the range and nothing
    else, so what it costs follows how many of those there are rather than how
    long the range is. Two seconds at 30 fps is 60 frames; a handful are keys."""
    frames, scale = cropper.sample_keyframes(face_video, **sample_kwargs())

    frames_in_range = 60
    assert 0 < len(frames) < frames_in_range / 4, (
        f"sampled {len(frames)} of {frames_in_range} frames"
    )
    assert scale == pytest.approx(cropper.DETECT_WIDTH / FRAME_W)
    assert frames[0].ndim == 2, "frames arrive already grey"
    assert frames[0].shape[1] == cropper.DETECT_WIDTH, "frames arrive already shrunk"


def test_the_keyframe_search_finds_the_face_where_it_was_drawn(face_video):
    center = cropper.face_center_from_keyframes(face_video, **sample_kwargs())
    assert center is not None
    assert abs(center - FACE_X) < 30, f"face found at {center}, drawn at {FACE_X}"


def test_the_keyframe_search_agrees_with_the_dense_scan(face_video):
    """The saving would not be worth having if it bought a different crop. The
    two searches look at different frames, so they are allowed to differ - by
    far less than the crop window is wide."""
    keyframes = cropper.face_center_from_keyframes(face_video, **sample_kwargs())
    dense = detect_face_center_x(face_video, start=0.0, end=2.0)

    assert keyframes is not None and dense is not None
    crop_w = int(FRAME_H * 9 / 16)
    assert abs(keyframes - dense) < crop_w / 10, (
        f"keyframes said {keyframes}, the dense scan said {dense}"
    )


def test_only_the_clips_own_range_is_sampled(moving_face_video):
    """The same bound the dense scan needs: the crop window is placed for one
    clip, so only that clip's frames may inform it."""
    first_half = cropper.face_center_from_keyframes(
        moving_face_video, **sample_kwargs(start=0.0, end=2.0)
    )
    second_half = cropper.face_center_from_keyframes(
        moving_face_video, **sample_kwargs(start=2.0, end=4.0)
    )

    assert first_half is not None and second_half is not None
    assert abs(first_half - 400) < 30, f"first half found the face at {first_half}"
    assert abs(second_half - FACE_X) < 30, f"second half found the face at {second_half}"


def test_the_sample_command_reads_keys_only_and_does_not_pad():
    """``-skip_frame nokey`` is what makes the cost follow the keyframes, and it
    is an input option - after ``-i`` it would be read as an output one and do
    nothing. ``-vsync 0`` is what stops ffmpeg writing each keyframe out once
    per frame it stands in for."""
    argv = cropper.build_keyframe_sample_command(
        Path("in.mp4"), start=3.0, end=8.0, width=640, height=360
    )

    assert argv[argv.index("-skip_frame") + 1] == "nokey"
    assert argv.index("-skip_frame") < argv.index("-i")
    assert argv.index("-ss") < argv.index("-i")
    assert argv[argv.index("-t") + 1] == "5.0"
    assert argv[argv.index("-vsync") + 1] == "0"
    assert argv[argv.index("-frames:v") + 1] == str(cropper.MAX_KEYFRAME_SAMPLES)
    assert argv[argv.index("-pix_fmt") + 1] == "gray"
    assert argv[-1] == "-"


def test_a_keyframe_answer_is_taken_without_the_dense_scan(monkeypatch, tmp_path):
    monkeypatch.setattr(cropper, "face_center_from_keyframes", lambda *a, **k: FACE_X)
    monkeypatch.setattr(
        cropper,
        "detect_face_center_x",
        lambda *a, **k: pytest.fail("the dense scan ran after the keyframes answered"),
    )

    assert cropper.face_center_for_range(
        tmp_path / "unused.mp4", **sample_kwargs()
    ) == FACE_X


def test_keyframes_with_no_face_fall_back_to_the_dense_scan(monkeypatch, tmp_path):
    """A range whose keyframes all catch a cutaway would place the window from
    nothing at all, so silence from the fast search is not an answer - it is a
    reason to do the work the fast search was avoiding."""
    monkeypatch.setattr(cropper, "face_center_from_keyframes", lambda *a, **k: None)
    monkeypatch.setattr(cropper, "detect_face_center_x", lambda *a, **k: FACE_X)

    assert cropper.face_center_for_range(
        tmp_path / "unused.mp4", **sample_kwargs()
    ) == FACE_X


def test_a_range_ffmpeg_will_not_read_samples_nothing(tmp_path):
    """A sampler that raised would take the crop stage down over a search it has
    a slower way to run."""
    frames, _scale = cropper.sample_keyframes(tmp_path / "missing.mp4", **sample_kwargs())
    assert frames == []


def test_the_range_is_cut_and_cropped_without_an_intermediate(moving_face_video, tmp_path):
    """Real ffmpeg, end to end: the second half of the source comes back as a
    1080x1920 clip of the right length, and the only file the stage wrote is
    that clip. The cut used to land a source-resolution copy of the range on
    disk first, purely for the crop to read it back and encode it again."""
    out = tmp_path / "segment.mp4"
    cropper.crop_range_to_vertical(moving_face_video, 2.0, 4.0, out)

    assert cropper.get_video_dimensions(out) == (1080, 1920)

    duration = float(
        ffmpeg_utils.run_ffmpeg([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "csv=p=0", str(out),
        ]).stdout.decode().strip()
    )
    assert abs(duration - 2.0) < 0.2, f"cut came back {duration}s long"

    written = sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".mp4")
    assert written == ["moving.mp4", "segment.mp4"], f"stage left {written} behind"
