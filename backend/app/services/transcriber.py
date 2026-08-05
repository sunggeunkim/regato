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
from app.services.ffmpeg_utils import probe_duration, stream_ffmpeg_stdout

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


# Signed 16-bit samples scale to the -1..1 floats the model's front end expects
# by their own full-scale value.
FULL_SCALE = np.float32(32768.0)

# How much slack is left above the length the container claims. The decode is
# allowed to run a little past it - a container's own duration is a header field
# and the audio it holds need not agree with it to the sample - and landing
# inside this margin is what keeps the waveform in one allocation.
CAPACITY_MARGIN_SECONDS = 5


class _Waveform:
    """The samples as they arrive, scaled into one array rather than several.

    The waveform is the largest thing this app builds in memory - an hour of
    speech is 220 MB of float32 - so the point of this class is that no second
    copy of it ever exists. ``capacity`` samples are allocated up front from the
    length the container claims and each chunk of signed 16-bit samples is
    scaled straight into its place.

    A container that under-reports its own audio is the one case that cannot be
    served from that allocation, so what runs past it is kept aside and joined
    on at the end. That is the old behaviour - a copy - for a file that earns
    it, rather than for every file.
    """

    def __init__(self, capacity: int):
        self._out = np.empty(max(capacity, 0), np.float32)
        self._filled = 0
        self._overflow: list[np.ndarray] = []
        self._leftover = b""

    def feed(self, chunk: bytes) -> None:
        """Take one chunk of the s16le stream. Chunk boundaries need not fall on
        sample boundaries, so an odd trailing byte waits for the next chunk."""
        if self._leftover:
            chunk = self._leftover + chunk
            self._leftover = b""
        if len(chunk) % 2:
            chunk, self._leftover = chunk[:-1], chunk[-1:]
        if not chunk:
            return

        samples = np.frombuffer(chunk, np.int16)
        room = min(len(self._out) - self._filled, len(samples))
        if room > 0:
            np.divide(
                samples[:room],
                FULL_SCALE,
                out=self._out[self._filled : self._filled + room],
            )
            self._filled += room
        if room < len(samples):
            self._overflow.append(samples[room:].astype(np.float32) / FULL_SCALE)

    def result(self) -> np.ndarray:
        filled = self._out[: self._filled]
        if not self._overflow:
            # A view of the one allocation, not a copy of it: joining even a
            # single array would double the waveform's footprint, which is the
            # whole thing being avoided here.
            return filled
        return np.concatenate([filled, *self._overflow])


def load_audio(video_path: Path) -> np.ndarray:
    """Decode a video's audio to the mono 16 kHz waveform Whisper wants.

    Same samples as handing the model a path and letting it decode for itself,
    and the same ffmpeg the rest of this app uses - so a container this machine
    can play is a container this can read.

    The waveform arrives a chunk at a time and is scaled into a single array
    sized from the file's own duration, because every other way of assembling it
    holds it more than once: capturing the whole of ffmpeg's output buffers it as
    bytes and then again as floats, and scaling with ``/`` rather than in place
    makes a third. Measured on an hour of audio, the process grew 550.0 MB the
    first way, 333.4 MB with the scaling in place, and 225.9 MB this way - which
    is 6.2 MB above the 219.7 MB the samples themselves take. The samples are
    identical in all three.
    """
    duration = probe_duration(video_path) or 0.0
    waveform = _Waveform(int(duration * SAMPLE_RATE) + SAMPLE_RATE * CAPACITY_MARGIN_SECONDS)
    stream_ffmpeg_stdout(build_audio_command(video_path), waveform.feed)
    return waveform.result()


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
