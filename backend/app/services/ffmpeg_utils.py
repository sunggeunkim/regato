import logging
import subprocess

from app.config import settings

logger = logging.getLogger(__name__)

_use_nvenc: bool | None = None


def run_ffmpeg(
    args: list[str],
    *,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """Execute an ffmpeg/ffprobe argv — the single execution seam for command builders.

    Output is captured so that on a non-zero exit the stderr is surfaced in the
    raised ``RuntimeError``, giving callers one consistent, diagnosable failure
    mode instead of a bare ``CalledProcessError`` per call site.
    """
    try:
        return subprocess.run(args, check=True, capture_output=True, timeout=timeout)
    except subprocess.CalledProcessError as e:
        stderr = e.stderr
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        raise RuntimeError(
            f"ffmpeg command failed (exit {e.returncode}): {(stderr or '')[-2000:]}"
        ) from e


def detect_nvenc() -> bool:
    """Check if h264_nvenc encoder is available in ffmpeg."""
    try:
        result = subprocess.run(
            ["ffmpeg", "-encoders"],
            capture_output=True, text=True, timeout=10,
        )
        return "h264_nvenc" in result.stdout
    except (subprocess.SubprocessError, FileNotFoundError):
        return False


def _resolve_nvenc() -> bool:
    """Resolve whether to use NVENC based on config setting."""
    mode = settings.ffmpeg_hwaccel.lower()
    if mode == "none":
        return False
    if mode == "cuda":
        return True
    # auto: detect
    available = detect_nvenc()
    if available:
        logger.info("NVENC detected — using h264_nvenc for video encoding")
    else:
        logger.info("NVENC not available — using libx264 for video encoding")
    return available


def _get_use_nvenc() -> bool:
    global _use_nvenc
    if _use_nvenc is None:
        _use_nvenc = _resolve_nvenc()
    return _use_nvenc


# NVENC preset roughly equivalent to libx264 "fast"
_NVENC_PRESET = "p4"

# Relocates the moov atom ahead of mdat. Any MP4 that a browser streams needs
# this: with moov at the end, a player cannot report the duration until it has
# fetched the entire file, so a long clip shows as 0:00. Required on every
# stage whose output can end up being the previewed file, not just the final
# export.
FASTSTART_ARGS = ["-movflags", "+faststart"]


def video_encode_args(crf: int = 18, preset: str = "fast") -> list[str]:
    """Return ffmpeg video codec args for CRF/quality-based encoding."""
    if _get_use_nvenc():
        return ["-c:v", "h264_nvenc", "-preset", _NVENC_PRESET, "-rc", "vbr", "-cq", str(crf)]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]


def video_encode_args_bitrate(
    bitrate: str,
    maxrate: str | None = None,
    bufsize: str | None = None,
    profile: str = "high",
    level: str = "4.2",
) -> list[str]:
    """Return ffmpeg video codec args for bitrate-based encoding."""
    base = ["-profile:v", profile, "-level:v", level, "-b:v", bitrate]
    if maxrate:
        base += ["-maxrate", maxrate]
    if bufsize:
        base += ["-bufsize", bufsize]

    if _get_use_nvenc():
        return ["-c:v", "h264_nvenc", "-preset", _NVENC_PRESET] + base
    return ["-c:v", "libx264"] + base
