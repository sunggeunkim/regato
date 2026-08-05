"""Where the 9:16 crop window is placed, and what it costs to find out.

Face detection is the one part of the crop stage that reads the video itself,
so it is also the part that can quietly cost more than the encode it feeds.
Two things keep it cheap and both are pinned here: frames nobody looks at are
never turned into images, and the frames that are looked at are searched on a
shrunk copy. Neither may change the answer, so the placement tests run against
a real video with a face drawn at a known position.
"""

import cv2
import numpy as np
import pytest

from app.services import cropper
from app.services.cropper import crop_to_vertical, detect_face_center_x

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
        "detect_face_center_x",
        lambda *a, **k: pytest.fail("face detection ran on an already-vertical source"),
    )
    commands = []
    monkeypatch.setattr(cropper, "run_ffmpeg", commands.append)

    crop_to_vertical(tmp_path / "in.mp4", tmp_path / "out.mp4")

    assert "crop=1080:1920:0:0" in " ".join(commands[0])


def test_a_landscape_source_crops_around_the_face(monkeypatch, tmp_path):
    monkeypatch.setattr(cropper, "get_video_dimensions", lambda _p: (FRAME_W, FRAME_H))
    monkeypatch.setattr(cropper, "detect_face_center_x", lambda *a, **k: FACE_X)
    commands = []
    monkeypatch.setattr(cropper, "run_ffmpeg", commands.append)

    crop_to_vertical(tmp_path / "in.mp4", tmp_path / "out.mp4")

    crop_w = int(FRAME_H * 9 / 16)
    x_offset = FACE_X - crop_w // 2
    assert f"crop={crop_w}:{FRAME_H}:{x_offset}:0" in " ".join(commands[0])
