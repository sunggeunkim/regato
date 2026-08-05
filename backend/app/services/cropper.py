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
    video_path: Path, sample_interval: int = 30, detect_width: int = DETECT_WIDTH
) -> int | None:
    """Sample frames and find the median horizontal center of detected faces.

    Only every ``sample_interval``-th frame is examined, and only those frames
    are turned into an image at all. The frames in between are pulled off the
    stream with ``grab``, which advances the decoder without the colour
    conversion and full-frame copy that ``read`` does on top of it - work that
    was being spent on twenty-nine of every thirty frames and then thrown away.
    """
    cap = cv2.VideoCapture(str(video_path))
    cascade = get_face_cascade()

    face_centers: list[float] = []
    frame_idx = 0

    while True:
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
    input_path: Path, output_path: Path, *, crop_w: int, height: int, x_offset: int
) -> list[str]:
    """Build the ffmpeg argv that crops to a 9:16 window and scales to 1080x1920."""
    return [
        "ffmpeg", "-y", "-i", str(input_path),
        "-vf", f"crop={crop_w}:{height}:{x_offset}:0,scale=1080:1920:flags=lanczos",
        *video_encode_args(),
        "-c:a", "copy",
        *FASTSTART_ARGS,
        str(output_path),
    ]


def crop_to_vertical(input_path: Path, output_path: Path) -> Path:
    """Crop landscape video to 9:16 portrait with smart face detection."""
    width, height = get_video_dimensions(input_path)

    # Target 9:16 ratio based on full height
    crop_w = int(height * 9 / 16)
    if crop_w > width:
        crop_w = width

    # Where that window sits. When it is already as wide as the video there is
    # nowhere to slide it and the offset is 0 whatever the faces say, so asking
    # is a whole decode of the clip spent on an answer we have. That is the
    # ordinary case for footage shot vertically, which arrives here to be scaled
    # rather than cropped.
    if crop_w >= width:
        x_offset = 0
    else:
        face_cx = detect_face_center_x(input_path)
        if face_cx is not None:
            x_offset = max(0, min(face_cx - crop_w // 2, width - crop_w))
        else:
            x_offset = (width - crop_w) // 2

    run_ffmpeg(
        build_crop_command(
            input_path, output_path, crop_w=crop_w, height=height, x_offset=x_offset
        )
    )
    return output_path
