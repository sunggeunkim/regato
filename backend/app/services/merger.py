from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args


def build_concat_command(clip_paths: list[Path], output: Path) -> list[str]:
    """Build the ffmpeg argv that concatenates clips via the concat filter (re-encodes)."""
    inputs = []
    filter_parts = []
    for i, path in enumerate(clip_paths):
        inputs.extend(["-i", str(path)])
        filter_parts.append(f"[{i}:v][{i}:a]")

    filter_complex = "".join(filter_parts) + f"concat=n={len(clip_paths)}:v=1:a=1[outv][outa]"

    return [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[outv]", "-map", "[outa]",
        *video_encode_args(),
        "-c:a", "aac", "-b:a", "128k",
        *FASTSTART_ARGS,
        str(output),
    ]


def build_crossfade_command(
    clip_paths: list[Path],
    durations: list[float],
    output: Path,
    fade_duration: float,
) -> list[str]:
    """Build the ffmpeg argv that crossfades every clip into one video in a single pass.

    All the clips go in as inputs and the fades are chained inside one filter
    graph, so the material is encoded exactly once however many clips there are.
    Folding them in a pair at a time instead means re-encoding everything joined
    so far at every join, and that cost grows with the square of the clip count -
    six eight-second clips paid for about two and a half minutes of encoding to
    produce forty-five seconds of video.

    ``xfade`` needs to be told where each join sits on the running timeline, and
    it counts from the start of the accumulated video rather than from the clip
    being folded in. Each fade also eats ``fade_duration`` of running time, so
    the offsets are worked out from the clip durations here rather than measured
    off an intermediate file that no longer exists. ``acrossfade`` needs no
    offset: it always joins the tail of one stream to the head of the next.

    Pure; this is the unit-test surface for the crossfade timeline math.
    """
    inputs: list[str] = []
    for path in clip_paths:
        inputs.extend(["-i", str(path)])

    last = len(clip_paths) - 1
    filter_parts: list[str] = []
    v_prev, a_prev = "[0:v]", "[0:a]"
    running = durations[0]

    for i in range(1, len(clip_paths)):
        offset = round(max(0.0, running - fade_duration), 3)
        v_out = "[outv]" if i == last else f"[v{i}]"
        a_out = "[outa]" if i == last else f"[a{i}]"
        filter_parts.append(
            f"{v_prev}[{i}:v]xfade=transition=fade:"
            f"duration={fade_duration}:offset={offset}{v_out}"
        )
        filter_parts.append(f"{a_prev}[{i}:a]acrossfade=d={fade_duration}{a_out}")
        v_prev, a_prev = v_out, a_out
        running = offset + durations[i]

    return [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[outv]", "-map", "[outa]",
        *video_encode_args(),
        "-c:a", "aac", "-b:a", "128k",
        *FASTSTART_ARGS,
        str(output),
    ]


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
    run_ffmpeg(build_concat_command(clip_paths, output))


def _merge_crossfade(clip_paths: list[Path], output: Path, fade_duration: float) -> None:
    """Merge clips with crossfade transitions using ffmpeg xfade filter.

    Every clip is measured up front because the single-pass filter graph has to
    know where each join lands before any of it runs.
    """
    durations = [_get_duration(p) for p in clip_paths]
    run_ffmpeg(build_crossfade_command(clip_paths, durations, output, fade_duration))


def _get_duration(video_path: Path) -> float:
    """Get video duration in seconds using ffprobe."""
    result = run_ffmpeg(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            str(video_path),
        ]
    )
    return float(result.stdout.decode().strip())
