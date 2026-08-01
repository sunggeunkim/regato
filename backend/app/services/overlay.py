import subprocess
import tempfile
from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS, video_encode_args


def _get_duration(video_path: Path) -> float:
    """Get video duration in seconds using ffprobe."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def _prepare_segment(
    media_path: Path,
    media_type: str,
    duration: float,
    output_path: Path,
    target_width: int = 1080,
    target_height: int = 1920,
) -> Path:
    """Convert an image or video overlay to a standardized video segment."""
    if media_type == "image":
        # Convert image to video with silent audio
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-loop", "1", "-i", str(media_path),
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-t", str(duration),
                "-vf", f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
                       f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2",
                *video_encode_args(), "-pix_fmt", "yuv420p",
                "-r", "30",
                "-c:a", "aac",
                "-shortest",
                str(output_path),
            ],
            check=True,
            capture_output=True,
        )
    else:
        # Scale/pad video to target dimensions
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", str(media_path),
                "-vf", f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
                       f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2",
                *video_encode_args(), "-pix_fmt", "yuv420p",
                "-r", "30",
                "-c:a", "aac",
                str(output_path),
            ],
            check=True,
            capture_output=True,
        )
    return output_path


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
    segments = []
    temp_files = []

    try:
        if intro_path and intro_path.exists() and intro_media_type:
            intro_prepared = output_path.parent / f"{output_path.stem}_intro_prep.mp4"
            _prepare_segment(intro_path, intro_media_type, intro_duration, intro_prepared)
            segments.append(intro_prepared)
            temp_files.append(intro_prepared)

        # Re-encode main video to ensure compatible format for concat
        main_prepared = output_path.parent / f"{output_path.stem}_main_prep.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", str(video_path),
                *video_encode_args(), "-pix_fmt", "yuv420p",
                "-r", "30",
                "-c:a", "aac",
                # This file is renamed to the output when there is nothing to
                # concat, so it has to be streamable in its own right.
                *FASTSTART_ARGS,
                str(main_prepared),
            ],
            check=True,
            capture_output=True,
        )
        segments.append(main_prepared)
        temp_files.append(main_prepared)

        if outro_path and outro_path.exists() and outro_media_type:
            outro_prepared = output_path.parent / f"{output_path.stem}_outro_prep.mp4"
            _prepare_segment(outro_path, outro_media_type, outro_duration, outro_prepared)
            segments.append(outro_prepared)
            temp_files.append(outro_prepared)

        if len(segments) == 1:
            # Only main video, no overlays to apply
            main_prepared.rename(output_path)
            return output_path

        # Create concat file
        concat_file = output_path.with_suffix(".txt")
        concat_file.write_text(
            "\n".join(f"file '{seg}'" for seg in segments),
            encoding="utf-8",
        )
        temp_files.append(concat_file)

        subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "concat", "-safe", "0",
                "-i", str(concat_file),
                "-c", "copy",
                *FASTSTART_ARGS,
                str(output_path),
            ],
            check=True,
            capture_output=True,
        )
    finally:
        for f in temp_files:
            if f.exists():
                f.unlink()

    return output_path
