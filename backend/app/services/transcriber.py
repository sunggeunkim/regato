import logging
import os
from pathlib import Path

import numpy as np

# Suppress ONNX Runtime C++ native GPU discovery warning on systems without GPU (e.g. WSL2).
# Must be set before importing onnxruntime (loaded by faster_whisper).
os.environ.setdefault("ORT_LOG_LEVEL", "3")  # 3 = ERROR

from faster_whisper import WhisperModel

from app.config import settings
from app.models import Transcript, TranscriptSegment, Word
from app.services.ffmpeg_utils import run_ffmpeg

logger = logging.getLogger(__name__)

_model: WhisperModel | None = None

# What the loaded model actually runs on, which is not always what was asked
# for. Recorded at construction because that is the only moment both branches
# below pass through.
_runtime: tuple[str, str] | None = None


def active_runtime() -> tuple[str, str]:
    """The device and compute type transcription is really using.

    Not the configured pair. When the GPU is unavailable the model falls back
    to CPU, so a record of what was *asked for* would be wrong in exactly the
    situation worth recording. Before any model has loaded there is nothing to
    report but the configuration, which is what the next load will attempt.
    """
    if _runtime is not None:
        return _runtime
    return settings.whisper_device, settings.whisper_compute_type


def _get_model() -> WhisperModel:
    global _model, _runtime
    if _model is None:
        try:
            _model = WhisperModel(
                settings.whisper_model_size,
                device=settings.whisper_device,
                compute_type=settings.whisper_compute_type,
            )
            _runtime = (settings.whisper_device, settings.whisper_compute_type)
        except Exception as exc:
            if settings.whisper_device == "cpu":
                raise
            logger.warning(
                "Whisper failed to initialize on device=%r (%s); falling back "
                "to CPU (compute_type=int8). Transcription will be slower until "
                "the GPU is restored and the backend restarted.",
                settings.whisper_device,
                exc,
            )
            _model = WhisperModel(
                settings.whisper_model_size,
                device="cpu",
                compute_type="int8",
            )
            _runtime = ("cpu", "int8")
    return _model


# What Whisper listens to: one channel at 16 kHz. Decoding to anything else
# would only be converted to this again before the model saw it.
SAMPLE_RATE = 16000


def build_audio_command(video_path: Path) -> list[str]:
    """Build the ffmpeg argv that decodes a video's audio onto standard output.

    Pure; this is the unit-test surface for the decode. The waveform goes down a
    pipe rather than into a file because it is read once, by the model, seconds
    after it is produced - and a file meant it was also *kept*: raw 16-bit mono
    at 16 kHz is 115 MB for an hour of video, written next to the source and
    then left there for the life of the job.
    """
    return [
        "ffmpeg", "-v", "error", "-i", str(video_path),
        "-vn",
        "-f", "s16le", "-acodec", "pcm_s16le",
        "-ar", str(SAMPLE_RATE), "-ac", "1",
        "-",
    ]


def load_audio(video_path: Path) -> np.ndarray:
    """Decode a video's audio to the mono 16 kHz waveform Whisper wants.

    Same samples as handing the model a path and letting it decode for itself,
    and the same ffmpeg the rest of this app uses - so a container this machine
    can play is a container this can read. Signed 16-bit samples scale to the
    -1..1 floats the model's front end expects by their own full-scale value.
    """
    raw = run_ffmpeg(build_audio_command(video_path)).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def transcribe(video_path: Path) -> Transcript:
    """Transcribe video audio using faster-whisper with word-level timestamps."""
    model = _get_model()
    segments_gen, info = model.transcribe(
        load_audio(video_path),
        word_timestamps=True,
        beam_size=5,
        language=None,
        vad_filter=True,
    )

    segments = []
    for seg in segments_gen:
        words = [
            Word(
                start=w.start,
                end=w.end,
                text=w.word.strip(),
                probability=w.probability,
            )
            for w in (seg.words or [])
        ]
        segments.append(
            TranscriptSegment(
                start=seg.start,
                end=seg.end,
                text=seg.text.strip(),
                words=words,
            )
        )

    return Transcript(
        segments=segments,
        language=info.language,
        duration=info.duration,
    )
