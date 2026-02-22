import subprocess
from pathlib import Path

from app.services.ffmpeg_utils import video_encode_args


def extract_clip(
    source: Path, start: float, end: float, output: Path, padding: float = 0.5
) -> Path:
    """Extract a clip from the source video using ffmpeg.

    Applies padding before/after for smoother transitions, clamped to 0.
    Uses re-encoding for frame-accurate cuts.
    """
    actual_start = max(0, start - padding)
    duration = (end + padding) - actual_start

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", str(actual_start),
            "-i", str(source),
            "-t", str(duration),
            *video_encode_args(),
            "-c:a", "aac", "-b:a", "128k",
            "-avoid_negative_ts", "make_zero",
            str(output),
        ],
        check=True,
        capture_output=True,
    )
    return output
