import json
import logging
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

_use_nvenc: bool | None = None

# How much of a piped output is held at once. Big enough that the read is not
# the cost and small enough that it never shows up beside what it is being
# turned into.
STDOUT_CHUNK_SIZE = 1 << 22  # 4 MiB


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


def stream_ffmpeg_stdout(
    args: list[str],
    on_chunk: Callable[[bytes], None],
    *,
    chunk_size: int | None = None,
) -> None:
    """Run an ffmpeg argv whose output *is* the data, a chunk at a time.

    ``run_ffmpeg`` captures the whole of standard output before the caller sees
    any of it, which is right for the ffprobe answers and error messages every
    other call here wants and wrong for a command whose output is a waveform:
    ``subprocess`` accumulates the chunks and then joins them, so an hour of
    audio is held twice before anything is done with it, and then a third time
    as whatever it is converted into.

    So this hands each chunk over as it arrives and keeps none of them. The
    failure mode is deliberately the same as ``run_ffmpeg``'s - a non-zero exit
    raises ``RuntimeError`` with ffmpeg's own stderr attached - which is the
    reason this lives here rather than as a bare ``Popen`` at the one call site.

    Standard error goes to a temporary file rather than to a second pipe,
    because a caller draining only stdout would deadlock the moment ffmpeg
    filled the stderr pipe it was not reading.
    """
    size = chunk_size or STDOUT_CHUNK_SIZE
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err)
        try:
            while True:
                chunk = proc.stdout.read(size)
                if not chunk:
                    break
                on_chunk(chunk)
        finally:
            proc.stdout.close()
            returncode = proc.wait()
        if returncode != 0:
            err.seek(0)
            message = err.read().decode("utf-8", "replace")
            raise RuntimeError(
                f"ffmpeg command failed (exit {returncode}): {message[-2000:]}"
            )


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


# ---------- joining files without re-encoding them ----------
#
# ffmpeg's concat demuxer can staple several files into one with a stream copy,
# which costs a read and a write rather than a decode and an encode. It only
# does so honestly when every piece already carries the same codec parameters:
# a copy-concat writes one set of H.264 sequence parameters - the first
# segment's - and every later segment is then decoded against them. Pieces that
# disagree produce a file that probes fine and falls apart on playback.
#
# So the parameters are read off each file first and compared. That reading is
# shared: the overlay stage matches an intro card to the clip it sits beside,
# and the merge stage checks that a run of clips already match each other.


@dataclass(frozen=True)
class MediaSpec:
    """The codec parameters that decide whether files can be stream-copied together."""

    width: int
    height: int
    fps: str
    pix_fmt: str
    video_codec: str
    profile: str | None = None
    level: int | None = None
    audio_codec: str | None = None
    sample_rate: int = 48000
    channels: int = 2

    @property
    def concat_ready(self) -> bool:
        """Whether this file can be a concat input without being re-encoded.

        Both streams have to be there and be the codecs the segments are built
        with, because a stream copy joins tracks rather than converting them: a
        clip with no audio next to an intro with a silent track is two
        different sets of streams, not one.
        """
        return self.video_codec == "h264" and self.audio_codec == "aac"

    @property
    def channel_layout(self) -> str:
        return "mono" if self.channels == 1 else "stereo"

    def encode_args(self) -> list[str]:
        """Video codec args that reproduce this spec's bitstream shape.

        Profile and level are pinned because they are written into the H.264
        sequence header, and a copy-concat keeps only the first segment's
        header for the whole track - a segment encoded at a different profile
        would be decoded against the wrong one.
        """
        args = [*video_encode_args()]
        if self.profile:
            args += ["-profile:v", _profile_arg(self.profile)]
        if self.level and self.level > 0:
            args += ["-level:v", f"{self.level // 10}.{self.level % 10}"]
        return args + ["-pix_fmt", self.pix_fmt, "-r", self.fps]

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None

    def audio_args(self) -> list[str]:
        """A silent track matching the clip's, or none at all when it has none.

        A stream copy joins track for track, so a segment carrying audio next
        to a clip that carries none is two different files as far as the concat
        is concerned.
        """
        if not self.has_audio:
            return ["-an"]
        return ["-c:a", "aac", "-ar", str(self.sample_rate), "-ac", str(self.channels)]

    def scale_filter(self) -> str:
        return (
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2"
        )


def _profile_arg(profile: str) -> str:
    """Turn ffprobe's profile name into the one libx264/nvenc take on input."""
    name = profile.lower()
    if "baseline" in name:
        return "baseline"
    if name.startswith("high"):
        return name.replace(" ", "")
    return "main" if "main" in name else "high"


def probe_spec(video_path: Path) -> MediaSpec | None:
    """Read the codec parameters of a video, or None if they cannot be read."""
    try:
        result = run_ffmpeg([
            "ffprobe", "-v", "error",
            "-show_streams",
            "-of", "json",
            str(video_path),
        ])
        streams = json.loads(result.stdout)["streams"]
    except (RuntimeError, ValueError, KeyError) as e:
        logger.warning("Could not probe %s: %s", video_path, e)
        return None

    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return None
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    fps = video.get("r_frame_rate") or "30"
    if fps.endswith("/1"):
        fps = fps[:-2]
    level = video.get("level")
    return MediaSpec(
        width=int(video["width"]),
        height=int(video["height"]),
        fps=fps if fps != "0/0" else "30",
        pix_fmt=video.get("pix_fmt") or "yuv420p",
        video_codec=video.get("codec_name") or "",
        profile=video.get("profile"),
        level=int(level) if isinstance(level, int) else None,
        audio_codec=audio.get("codec_name") if audio else None,
        sample_rate=int(audio.get("sample_rate", 48000)) if audio else 48000,
        channels=int(audio.get("channels", 2)) if audio else 2,
    )


def probe_duration(media_path: Path) -> float | None:
    """Read how long a media file runs, or None if it cannot be read.

    Blocking, like every other ffprobe call here: an async caller has to hand it
    to a thread rather than run it on the event loop.
    """
    try:
        result = run_ffmpeg([
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "csv=p=0",
            str(media_path),
        ], timeout=30)
        return float(result.stdout.decode().strip())
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        logger.warning("Could not read duration of %s: %s", media_path, e)
        return None


# How wide a still cut out of a video is allowed to be. Every one of these is
# drawn small - a cell in the scene picker's grid, a poster behind a clip card -
# so a still at the source's own resolution is bytes nobody looks at.
THUMB_WIDTH = 480

# The quality scale is 2-31, lower being better. 2 is near-lossless and pointless
# on an image about to be drawn a quarter of its size; 4 is visually the same
# here and materially smaller.
THUMB_QUALITY = "4"


def build_frame_thumbnail_command(
    video_path: Path,
    timestamp: float,
    output_path: Path,
    width: int = THUMB_WIDTH,
) -> list[str]:
    """Build the ffmpeg argv that cuts one still out of a video.

    Pure. ``-ss`` sits before ``-i`` so ffmpeg seeks to the nearest keyframe
    rather than decoding up to the timestamp. The ``min`` in the scale leaves a
    source narrower than the cap alone rather than blowing it up, and the ``-2``
    height follows the aspect ratio and stays even, which 4:2:0 chroma needs.

    Two callers want the same picture for different reasons - a scene's
    thumbnail in the picker's grid, and a clip's poster behind its card - so the
    command lives here rather than in either of them.
    """
    return [
        "ffmpeg", "-y",
        "-ss", str(timestamp),
        "-i", str(video_path),
        "-frames:v", "1",
        "-an",
        "-vf", f"scale='min({width},iw)':-2",
        "-q:v", THUMB_QUALITY,
        str(output_path),
    ]


def write_frame_thumbnail(
    video_path: Path,
    timestamp: float,
    output_path: Path,
    width: int = THUMB_WIDTH,
) -> Path:
    """Cut one still out of a video and write it as a JPEG.

    Blocking, like every other ffmpeg call here: an async caller hands it to a
    thread rather than running it on the event loop.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(build_frame_thumbnail_command(video_path, timestamp, output_path, width))
    return output_path


def write_concat_list(paths: list[Path], list_path: Path) -> Path:
    """Write the file list the concat demuxer reads."""
    list_path.write_text(
        "\n".join(f"file '{p}'" for p in paths),
        encoding="utf-8",
    )
    return list_path


def build_concat_copy_command(list_path: Path, output: Path) -> list[str]:
    """Build the ffmpeg argv that staples the listed files together bit for bit."""
    return [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(list_path),
        "-c", "copy",
        *FASTSTART_ARGS,
        str(output),
    ]
