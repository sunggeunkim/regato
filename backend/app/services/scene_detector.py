import subprocess
from pathlib import Path


def detect_scenes(video_path: Path, threshold: float = 0.4) -> list[float]:
    """Detect scene changes using ffmpeg's select filter. Returns list of timestamps."""
    # Use ffprobe with scene detection
    result = subprocess.run(
        [
            "ffprobe", "-v", "quiet",
            "-show_entries", "frame=pts_time",
            "-of", "csv=p=0",
            "-f", "lavfi",
            f"movie={video_path},select=gt(scene\\,{threshold})",
        ],
        capture_output=True, text=True,
    )
    timestamps = []
    for line in result.stdout.strip().splitlines():
        try:
            timestamps.append(float(line.strip()))
        except ValueError:
            continue
    return timestamps
