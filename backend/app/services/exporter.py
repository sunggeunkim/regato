from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args_bitrate

# What the preview is encoded for: a browser, over the network, right now.
#
# Every other video the renderer writes is a master - CRF/CQ quality-targeted,
# with no ceiling on bitrate - because something downstream re-encodes it. The
# preview is the one file nothing re-encodes: it goes straight down the wire to
# a <video> element. Handing that file a master is what makes playback stutter,
# because a quality target says nothing about bits per second and NVENC's VBR
# will happily spend 30 Mbit/s on a busy 1080x1920 frame. A cap of 4 Mbit/s is
# what the platform exports already consider enough for the same footage.
#
# Resolution stays at the clip's own 1080x1920. Captions are the product, and a
# preview that downscales them is a preview that can't answer the question
# people open it to ask.
PREVIEW_PRESET = {
    "video_bitrate": "4000k",
    "audio_bitrate": "128k",
    "audio_sample_rate": "48000",
    "fps": 30,
}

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


def build_preview_command(input_path: Path, output_path: Path) -> list[str]:
    """Build the ffmpeg argv that turns a finished clip into its preview.

    Unlike a platform export this carries no ``-t``: an export is trimmed to
    what a platform will accept, whereas a preview that stopped short of the
    end would read as a clip that renders wrong.

    Pure: no I/O beyond the cached NVENC capability probe in
    ``video_encode_args_bitrate``. This is the unit-test surface for preview
    encoding.
    """
    bitrate = PREVIEW_PRESET["video_bitrate"]
    bufsize = str(int(bitrate.replace("k", "")) * 2) + "k"

    return [
        "ffmpeg", "-y", "-i", str(input_path),
        *video_encode_args_bitrate(
            bitrate=bitrate,
            maxrate=bitrate,
            bufsize=bufsize,
        ),
        "-pix_fmt", "yuv420p",
        "-r", str(PREVIEW_PRESET["fps"]),
        "-c:a", "aac", "-b:a", PREVIEW_PRESET["audio_bitrate"],
        "-ar", PREVIEW_PRESET["audio_sample_rate"], "-ac", "2",
        *FASTSTART_ARGS,
        str(output_path),
    ]


def render_preview(input_path: Path, output_path: Path) -> Path:
    """Encode the streaming rendition of a finished clip."""
    run_ffmpeg(build_preview_command(input_path, output_path))
    return output_path
