from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args_bitrate

PLATFORM_PRESETS = {
    "instagram": {
        "video_bitrate": "3500k",
        "audio_bitrate": "128k",
        "audio_sample_rate": "48000",
        "max_duration": 90,
        "fps": 30,
    },
    "youtube": {
        "video_bitrate": "8000k",
        "audio_bitrate": "192k",
        "audio_sample_rate": "48000",
        "max_duration": 60,
        "fps": 30,
    },
    "tiktok": {
        "video_bitrate": "4000k",
        "audio_bitrate": "128k",
        "audio_sample_rate": "48000",
        "max_duration": 60,
        "fps": 30,
    },
    "universal": {
        "video_bitrate": "8000k",
        "audio_bitrate": "192k",
        "audio_sample_rate": "48000",
        "max_duration": 180,
        "fps": 30,
    },
}


def build_export_command(
    input_path: Path,
    platform: str,
    output_path: Path,
    max_duration_override: int | None = None,
) -> list[str]:
    """Build the ffmpeg argv that exports a video with a platform's encoding preset.

    Pure: no I/O beyond the cached NVENC capability probe in
    ``video_encode_args_bitrate``. This is the unit-test surface for export encoding.
    """
    preset = PLATFORM_PRESETS[platform]
    max_bitrate = preset["video_bitrate"]
    bufsize = str(int(max_bitrate.replace("k", "")) * 2) + "k"
    max_dur = max_duration_override if max_duration_override is not None else preset["max_duration"]

    return [
        "ffmpeg", "-y", "-i", str(input_path),
        *video_encode_args_bitrate(
            bitrate=max_bitrate,
            maxrate=max_bitrate,
            bufsize=bufsize,
        ),
        "-pix_fmt", "yuv420p",
        "-r", str(preset["fps"]),
        "-c:a", "aac", "-b:a", preset["audio_bitrate"],
        "-ar", preset["audio_sample_rate"], "-ac", "2",
        *FASTSTART_ARGS,
        "-t", str(max_dur),
        str(output_path),
    ]


def export_for_platform(
    input_path: Path,
    platform: str,
    output_path: Path,
    max_duration_override: int | None = None,
) -> Path:
    """Export a video with platform-specific encoding presets."""
    run_ffmpeg(build_export_command(input_path, platform, output_path, max_duration_override))
    return output_path
