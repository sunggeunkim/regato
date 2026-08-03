import logging
import os
import subprocess
from pathlib import Path

# Suppress ONNX Runtime C++ native GPU discovery warning on systems without GPU (e.g. WSL2).
# Must be set before importing onnxruntime (loaded by faster_whisper).
os.environ.setdefault("ORT_LOG_LEVEL", "3")  # 3 = ERROR

from faster_whisper import WhisperModel

from app.config import settings
from app.models import Transcript, TranscriptSegment, Word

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


def extract_audio(video_path: Path, audio_path: Path) -> Path:
    """Extract 16kHz mono WAV audio from video for Whisper."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(video_path),
            "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
            str(audio_path),
        ],
        check=True,
        capture_output=True,
    )
    return audio_path


def transcribe(video_path: Path, job_dir: Path) -> Transcript:
    """Transcribe video audio using faster-whisper with word-level timestamps."""
    audio_path = job_dir / "audio.wav"
    extract_audio(video_path, audio_path)

    model = _get_model()
    segments_gen, info = model.transcribe(
        str(audio_path),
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
