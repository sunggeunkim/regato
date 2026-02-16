import subprocess
import tempfile
from pathlib import Path


def merge_clips(
    clip_paths: list[Path],
    output: Path,
    transition: str = "cut",
    fade_duration: float = 0.5,
) -> Path:
    """Merge multiple video clips into one using ffmpeg.

    Args:
        clip_paths: List of input video file paths in merge order.
        output: Output file path.
        transition: "cut" for direct concatenation, "crossfade" for xfade transitions.
        fade_duration: Duration of crossfade in seconds (only used when transition="crossfade").

    Returns:
        The output path.
    """
    if len(clip_paths) < 2:
        raise ValueError("At least 2 clips are required to merge")

    for p in clip_paths:
        if not p.exists():
            raise FileNotFoundError(f"Clip file not found: {p}")

    output.parent.mkdir(parents=True, exist_ok=True)

    if transition == "cut":
        _merge_concat(clip_paths, output)
    elif transition == "crossfade":
        _merge_crossfade(clip_paths, output, fade_duration)
    else:
        raise ValueError(f"transition must be 'cut' or 'crossfade', got '{transition}'")

    return output


def _merge_concat(clip_paths: list[Path], output: Path) -> None:
    """Merge clips using ffmpeg concat filter (re-encodes for consistent output)."""
    inputs = []
    filter_parts = []
    for i, path in enumerate(clip_paths):
        inputs.extend(["-i", str(path)])
        filter_parts.append(f"[{i}:v][{i}:a]")

    filter_complex = "".join(filter_parts) + f"concat=n={len(clip_paths)}:v=1:a=1[outv][outa]"

    subprocess.run(
        [
            "ffmpeg", "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(output),
        ],
        check=True,
        capture_output=True,
    )


def _merge_crossfade(clip_paths: list[Path], output: Path, fade_duration: float) -> None:
    """Merge clips with crossfade transitions using ffmpeg xfade filter."""
    if len(clip_paths) == 2:
        # Simple two-clip crossfade
        duration = _get_duration(clip_paths[0])
        offset = max(0, duration - fade_duration)
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", str(clip_paths[0]),
                "-i", str(clip_paths[1]),
                "-filter_complex",
                f"[0:v][1:v]xfade=transition=fade:duration={fade_duration}:offset={offset}[outv];"
                f"[0:a][1:a]acrossfade=d={fade_duration}[outa]",
                "-map", "[outv]", "-map", "[outa]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(output),
            ],
            check=True,
            capture_output=True,
        )
    else:
        # Chain crossfades for 3+ clips
        # Build incrementally: merge first two, then merge result with next, etc.
        with tempfile.TemporaryDirectory() as tmpdir:
            current = clip_paths[0]
            for i in range(1, len(clip_paths)):
                temp_output = Path(tmpdir) / f"merge_step_{i}.mp4"
                duration = _get_duration(current)
                offset = max(0, duration - fade_duration)
                subprocess.run(
                    [
                        "ffmpeg", "-y",
                        "-i", str(current),
                        "-i", str(clip_paths[i]),
                        "-filter_complex",
                        f"[0:v][1:v]xfade=transition=fade:duration={fade_duration}:offset={offset}[outv];"
                        f"[0:a][1:a]acrossfade=d={fade_duration}[outa]",
                        "-map", "[outv]", "-map", "[outa]",
                        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
                        "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart",
                        str(temp_output),
                    ],
                    check=True,
                    capture_output=True,
                )
                current = temp_output

            # Copy final result to output
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(current), "-c", "copy", str(output)],
                check=True,
                capture_output=True,
            )


def _get_duration(video_path: Path) -> float:
    """Get video duration in seconds using ffprobe."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(result.stdout.strip())
