from pathlib import Path

from app.services.ffmpeg_utils import run_ffmpeg, video_encode_args


def build_extract_command(
    source: Path, start: float, end: float, output: Path
) -> list[str]:
    """Build the ffmpeg argv for a frame-accurate clip extraction.

    Cuts exactly the range asked for. Half a second either side used to be
    added to soften the boundaries, but a clip stitched from several ranges
    then contained the material between them - a second of it at every join,
    which is precisely the footage the clip was assembled to exclude. It also
    left the recorded duration shorter than the video it described.

    Pure; this is the unit-test surface for the cut math.
    """
    actual_start = max(0.0, start)
    duration = end - actual_start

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
    source: Path, start: float, end: float, output: Path
) -> Path:
    """Extract a clip from the source video using ffmpeg (re-encodes for accuracy)."""
    run_ffmpeg(build_extract_command(source, start, end, output))
    return output
