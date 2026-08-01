import subprocess
from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS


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


def mix_audio(
    video_path: Path,
    audio_track_path: Path,
    output_path: Path,
    volume: float = 0.15,
    fade_in: float = 1.0,
    fade_out: float = 1.0,
) -> Path:
    """Mix background music into video, preserving original audio."""
    volume = max(0.0, min(1.0, volume))
    duration = _get_duration(video_path)

    fade_out_start = max(0, duration - fade_out)

    filter_complex = (
        f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{duration},"
        f"afade=t=in:st=0:d={fade_in},"
        f"afade=t=out:st={fade_out_start}:d={fade_out},"
        f"volume={volume}[music];"
        f"[0:a][music]amix=inputs=2:duration=first:dropout_transition=0[out]"
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-i", str(audio_track_path),
            "-filter_complex", filter_complex,
            "-map", "0:v",
            "-map", "[out]",
            "-c:v", "copy",
            "-c:a", "aac",
            *FASTSTART_ARGS,
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )
    return output_path
