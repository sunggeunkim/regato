from pathlib import Path

import cv2
import numpy as np

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args


# Faces are looked for on a copy of the frame shrunk to this width. Haar
# detection cost grows with the pixel count, so a 1080p frame costs about nine
# times what the same frame costs at 640 wide - and the answer barely moves: a
# face big enough to crop around is still plainly a face at 640, and measured
# centres shift by a couple of pixels on a number that goes on to place a crop
# window over a thousand pixels wide.
DETECT_WIDTH = 640

# The smallest face worth cropping around, in pixels of the source frame. It is
# scaled down along with the frame so the threshold keeps meaning the same thing
# whatever resolution the source happens to be.
MIN_FACE_PX = 60

_face_cascade: cv2.CascadeClassifier | None = None


def get_face_cascade() -> cv2.CascadeClassifier:
    """The Haar face cascade, loaded once for the process.

    Re-reading the XML on every call cost more than looking at some of the
    frames it was then asked about, and the classifier holds no per-call state.
    """
    global _face_cascade
    if _face_cascade is None:
        _face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
    return _face_cascade


def face_center_in_frame(
    frame: np.ndarray, cascade: cv2.CascadeClassifier, detect_width: int = DETECT_WIDTH
) -> float | None:
    """The horizontal centre of the largest face in one frame, in source pixels.

    Detection runs on a shrunk copy when the frame is wider than
    ``detect_width``; the centre it finds is scaled back up, so the caller never
    has to know what size the search actually ran at.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]

    scale = 1.0
    if detect_width and width > detect_width:
        scale = detect_width / width
        gray = cv2.resize(
            gray,
            (detect_width, max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    min_face = max(1, round(MIN_FACE_PX * scale))
    faces = cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=5, minSize=(min_face, min_face)
    )
    if len(faces) == 0:
        return None

    x, _y, w, _h = max(faces, key=lambda f: f[2] * f[3])
    return (x + w / 2) / scale


def detect_face_center_x(
    video_path: Path,
    sample_interval: int = 30,
    detect_width: int = DETECT_WIDTH,
    start: float | None = None,
    end: float | None = None,
) -> int | None:
    """Sample frames and find the median horizontal center of detected faces.

    Only every ``sample_interval``-th frame is examined, and only those frames
    are turned into an image at all. The frames in between are pulled off the
    stream with ``grab``, which advances the decoder without the colour
    conversion and full-frame copy that ``read`` does on top of it - work that
    was being spent on twenty-nine of every thirty frames and then thrown away.

    ``start`` and ``end`` narrow the search to one range of the video. The crop
    window is placed for one clip, so only that clip's frames can inform it -
    and the video handed in is now the whole source, which is minutes long where
    the clip is seconds. Without the range this would read the entire source to
    place a window over half a minute of it.
    """
    cap = cv2.VideoCapture(str(video_path))
    cascade = get_face_cascade()

    if start:
        cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000.0)

    # How many frames of the range there are to look at. The frame rate is what
    # turns the range into a count; when the container will not say, the budget
    # is dropped and the search runs to the end of the stream - slower than it
    # needs to be, never wrong.
    max_frames: int | None = None
    if end is not None:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        if fps > 0:
            max_frames = max(1, round((end - (start or 0.0)) * fps))

    face_centers: list[float] = []
    frame_idx = 0

    while max_frames is None or frame_idx < max_frames:
        if frame_idx % sample_interval == 0:
            ok, frame = cap.read()
        else:
            ok, frame = cap.grab(), None
        if not ok:
            break
        if frame is not None:
            center = face_center_in_frame(frame, cascade, detect_width)
            if center is not None:
                face_centers.append(center)
        frame_idx += 1

    cap.release()

    if face_centers:
        return int(np.median(face_centers))
    return None


def get_video_dimensions(video_path: Path) -> tuple[int, int]:
    """Get video width and height using ffprobe."""
    result = run_ffmpeg(
        [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "csv=p=0",
            str(video_path),
        ]
    )
    width, height = map(int, result.stdout.decode().strip().split(","))
    return width, height


def build_crop_command(
    input_path: Path,
    output_path: Path,
    *,
    crop_w: int,
    height: int,
    x_offset: int,
    start: float,
    duration: float,
) -> list[str]:
    """Build the ffmpeg argv that cuts one range and crops it to 1080x1920.

    Cutting and cropping are one pass because they were never two jobs: the cut
    used to be written out at the source's own resolution purely so the crop
    could read it back and encode it again, which is two full encodes for one
    segment and an intermediate the size of the source range. Everything the cut
    knew - the range - is an argument to the same command as the crop filter.

    The range is cut exactly as asked. Half a second either side used to be
    added to soften the boundaries, but a clip stitched from several ranges then
    contained the material between them - a second of it at every join, which is
    precisely the footage the clip was assembled to exclude. It also left the
    recorded duration shorter than the video it described.

    Pure; this is the unit-test surface for both the cut math and the crop
    window.
    """
    return [
        "ffmpeg", "-y",
        "-ss", str(start),
        "-i", str(input_path),
        "-t", str(duration),
        "-vf", f"crop={crop_w}:{height}:{x_offset}:0,scale=1080:1920:flags=lanczos",
        *video_encode_args(),
        "-c:a", "aac", "-b:a", "128k",
        "-avoid_negative_ts", "make_zero",
        *FASTSTART_ARGS,
        str(output_path),
    ]


def crop_range_to_vertical(
    source: Path, start: float, end: float, output_path: Path
) -> Path:
    """Cut one range of a source video and crop it to 9:16 portrait, in one pass.

    Face detection decides where the crop window sits, and it reads the same
    range of the same source the cut does.
    """
    width, height = get_video_dimensions(source)
    actual_start = max(0.0, start)

    # Target 9:16 ratio based on full height
    crop_w = int(height * 9 / 16)
    if crop_w > width:
        crop_w = width

    # Where that window sits. When it is already as wide as the video there is
    # nowhere to slide it and the offset is 0 whatever the faces say, so asking
    # is a whole decode of the range spent on an answer we have. That is the
    # ordinary case for footage shot vertically, which arrives here to be scaled
    # rather than cropped.
    if crop_w >= width:
        x_offset = 0
    else:
        face_cx = detect_face_center_x(source, start=actual_start, end=end)
        if face_cx is not None:
            x_offset = max(0, min(face_cx - crop_w // 2, width - crop_w))
        else:
            x_offset = (width - crop_w) // 2

    run_ffmpeg(
        build_crop_command(
            source,
            output_path,
            crop_w=crop_w,
            height=height,
            x_offset=x_offset,
            start=actual_start,
            duration=end - actual_start,
        )
    )
    return output_path
