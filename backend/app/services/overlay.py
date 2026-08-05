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

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from app.services.ffmpeg_utils import FASTSTART_ARGS, run_ffmpeg, video_encode_args

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MediaSpec:
    """The parameters an intro/outro has to reproduce to concat with a clip."""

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


# What a clip out of this pipeline looks like. Only reached when ffprobe cannot
# read the main video at all, which means the concat is going to fail anyway -
# the point is to fail in ffmpeg with its own message rather than here.
DEFAULT_SPEC = MediaSpec(
    width=1080, height=1920, fps="30", pix_fmt="yuv420p", video_codec="h264"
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

        concat_file = output_path.with_suffix(".txt")
        concat_file.write_text(
            "\n".join(f"file '{seg}'" for seg in segments),
            encoding="utf-8",
        )
        temp_files.append(concat_file)

        run_ffmpeg([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            *FASTSTART_ARGS,
            str(output_path),
        ])
    finally:
        for f in temp_files:
            if f.exists():
                f.unlink()

    return output_path
