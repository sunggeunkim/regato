from pathlib import Path

from app.services.ffmpeg_utils import run_ffmpeg, video_encode_args


def build_extract_command(
    source: Path, start: float, end: float, output: Path, padding: float = 0.5
) -> list[str]:
    """Build the ffmpeg argv for a frame-accurate clip extraction.

    Applies padding before/after for smoother transitions, clamped to 0. Pure;
    this is the unit-test surface for the cut math.
    """
    actual_start = max(0, start - padding)
    duration = (end + padding) - actual_start

    return [
        "ffmpeg", "-y",
        "-ss", str(actual_start),
        "-i", str(source),
        "-t", str(duration),
        *video_encode_args(),
        "-c:a", "aac", "-b:a", "128k",
        "-avoid_negative_ts", "make_zero",
        str(output),
    ]


def extract_clip(
    source: Path, start: float, end: float, output: Path, padding: float = 0.5
) -> Path:
    """Extract a clip from the source video using ffmpeg (re-encodes for accuracy)."""
    run_ffmpeg(build_extract_command(source, start, end, output, padding))
    return output
