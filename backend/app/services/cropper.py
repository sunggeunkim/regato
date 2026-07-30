from pathlib import Path

import cv2
import numpy as np

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args


def detect_face_center_x(video_path: Path, sample_interval: int = 30) -> int | None:
    """Sample frames and find the median horizontal center of detected faces."""
    cap = cv2.VideoCapture(str(video_path))
    face_cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )

    face_centers = []
    frame_idx = 0

    while cap.isOpened():
        ret, frame = cap.read()
        if not ret:
            break
        if frame_idx % sample_interval == 0:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60)
            )
            if len(faces) > 0:
                largest = max(faces, key=lambda f: f[2] * f[3])
                x, y, w, h = largest
                face_centers.append(x + w // 2)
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

    # Find crop offset via face detection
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
