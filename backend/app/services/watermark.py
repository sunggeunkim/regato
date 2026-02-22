import subprocess
from pathlib import Path

from app.services.ffmpeg_utils import video_encode_args

POSITION_MAP = {
    "top-left": "10:10",
    "top-right": "main_w-overlay_w-10:10",
    "bottom-left": "10:main_h-overlay_h-10",
    "bottom-right": "main_w-overlay_w-10:main_h-overlay_h-10",
}


def apply_watermark(
    video_path: Path,
    watermark_path: Path,
    output_path: Path,
    position: str = "bottom-right",
    opacity: float = 0.5,
) -> Path:
    """Overlay a semi-transparent watermark image onto video."""
    pos = POSITION_MAP.get(position, POSITION_MAP["bottom-right"])

    # Scale watermark to max 15% of video width, then apply opacity
    filter_complex = (
        f"[1:v]scale=iw*0.15:-1,format=rgba,colorchannelmixer=aa={opacity}[wm];"
        f"[0:v][wm]overlay={pos}[out]"
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-i", str(watermark_path),
            "-filter_complex", filter_complex,
            "-map", "[out]", "-map", "0:a?",
            *video_encode_args(),
            "-c:a", "copy",
            str(output_path),
        ],
        check=True, capture_output=True,
    )
    return output_path
