"""Putting an intro and/or an outro either side of a finished clip.

The three pieces are joined with ffmpeg's concat demuxer and a stream copy, so
nothing is re-encoded at the join. The catch is that a stream copy only works
when every piece already carries the same codec parameters, and the way this
module used to guarantee that was to re-encode all three - including the clip
itself, which is the long one and which the stages upstream have already
encoded to exactly the shape we want.

So the direction is reversed: read the clip's own parameters and build the
intro and outro to match it. The clip is then handed to the concat straight
from disk. A two-second intro card is encoded instead of a two-second card plus
a whole clip - measured on 30s of 1080x1920, 5.62s against 0.92s.

A clip that is not concat-ready (not h264, or carrying no AAC audio track for
the intro's silence to sit next to) still goes through the old re-encode. The
parameters are then read back off *that* file, so the segments match whichever
path produced the main piece.
"""

import logging
from pathlib import Path

from app.services.ffmpeg_utils import (
    FASTSTART_ARGS,
    MediaSpec,
    build_concat_copy_command,
    probe_spec,
    run_ffmpeg,
    video_encode_args,
    write_concat_list,
)

logger = logging.getLogger(__name__)

# `MediaSpec` and `probe_spec` used to live here. They moved to ffmpeg_utils
# when the merge stage started asking the same question this one does - whether
# a set of files can be stapled together without being re-encoded - because two
# homes for that answer is how the two stages end up disagreeing about it. They
# are re-exported so this module still reads as their point of use.
__all__ = ["MediaSpec", "probe_spec", "apply_overlays", "DEFAULT_SPEC"]


# What a clip out of this pipeline looks like. Only reached when ffprobe cannot
# read the main video at all, which means the concat is going to fail anyway -
# the point is to fail in ffmpeg with its own message rather than here.
DEFAULT_SPEC = MediaSpec(
    width=1080, height=1920, fps="30", pix_fmt="yuv420p", video_codec="h264"
)


def build_image_segment_command(
    image_path: Path, duration: float, output_path: Path, spec: MediaSpec
) -> list[str]:
    """A still image held for `duration`, with a silent track beside it."""
    silence = (
        ["-f", "lavfi", "-i", f"anullsrc=r={spec.sample_rate}:cl={spec.channel_layout}"]
        if spec.has_audio
        else []
    )
    return [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(image_path),
        *silence,
        "-t", str(duration),
        "-vf", spec.scale_filter(),
        *spec.encode_args(),
        *spec.audio_args(),
        "-shortest",
        str(output_path),
    ]


def build_video_segment_command(
    media_path: Path, output_path: Path, spec: MediaSpec
) -> list[str]:
    return [
        "ffmpeg", "-y",
        "-i", str(media_path),
        "-vf", spec.scale_filter(),
        *spec.encode_args(),
        *spec.audio_args(),
        str(output_path),
    ]


def _prepare_segment(
    media_path: Path,
    media_type: str,
    duration: float,
    output_path: Path,
    spec: MediaSpec,
) -> Path:
    """Convert an image or video overlay into a segment matching `spec`."""
    if media_type == "image":
        run_ffmpeg(build_image_segment_command(media_path, duration, output_path, spec))
    else:
        run_ffmpeg(build_video_segment_command(media_path, output_path, spec))
    return output_path


def _concat_input_for_main(video_path: Path, output_path: Path) -> tuple[Path, MediaSpec, Path | None]:
    """The clip as a concat input, plus the spec the other segments must match.

    Returns the file to feed the concat, its spec, and a temp file to delete
    afterwards (None when the clip itself was used, which is the normal case).
    """
    spec = probe_spec(video_path)
    if spec and spec.concat_ready:
        return video_path, spec, None

    logger.info("Re-encoding %s for concat: %s", video_path.name, spec)
    prepared = output_path.parent / f"{output_path.stem}_main_prep.mp4"
    run_ffmpeg([
        "ffmpeg", "-y",
        "-i", str(video_path),
        *video_encode_args(), "-pix_fmt", "yuv420p",
        "-r", "30",
        "-c:a", "aac",
        str(prepared),
    ])
    return prepared, probe_spec(prepared) or DEFAULT_SPEC, prepared


def apply_overlays(
    video_path: Path,
    output_path: Path,
    intro_path: Path | None = None,
    intro_media_type: str | None = None,
    intro_duration: float = 2.0,
    outro_path: Path | None = None,
    outro_media_type: str | None = None,
    outro_duration: float = 3.0,
) -> Path:
    """Concatenate intro and/or outro with the main video."""
    has_intro = bool(intro_path and intro_path.exists() and intro_media_type)
    has_outro = bool(outro_path and outro_path.exists() and outro_media_type)

    if not (has_intro or has_outro):
        # Nothing to join. The clip is already the finished video and the only
        # thing left to give it is a moov atom the browser can reach, which is
        # a remux - re-encoding it here would be a full pass for no change.
        run_ffmpeg([
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-c", "copy",
            *FASTSTART_ARGS,
            str(output_path),
        ])
        return output_path

    temp_files: list[Path] = []
    try:
        main_segment, spec, main_temp = _concat_input_for_main(video_path, output_path)
        if main_temp:
            temp_files.append(main_temp)

        segments = []
        if has_intro:
            intro_prepared = output_path.parent / f"{output_path.stem}_intro_prep.mp4"
            temp_files.append(intro_prepared)
            _prepare_segment(
                intro_path, intro_media_type, intro_duration, intro_prepared, spec
            )
            segments.append(intro_prepared)

        segments.append(main_segment)

        if has_outro:
            outro_prepared = output_path.parent / f"{output_path.stem}_outro_prep.mp4"
            temp_files.append(outro_prepared)
            _prepare_segment(
                outro_path, outro_media_type, outro_duration, outro_prepared, spec
            )
            segments.append(outro_prepared)

        concat_file = write_concat_list(segments, output_path.with_suffix(".txt"))
        temp_files.append(concat_file)

        run_ffmpeg(build_concat_copy_command(concat_file, output_path))
    finally:
        for f in temp_files:
            if f.exists():
                f.unlink()

    return output_path
