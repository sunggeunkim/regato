"""Transcription reads the video's audio; it does not keep a copy of it.

Whisper listens to one channel at 16 kHz, and the audio used to be decoded to
exactly that and written next to the job's source video as ``audio.wav`` - raw
16-bit samples, so 115 MB for an hour of video. It was read once, by the model,
seconds later, and then never again and never removed: every job transcribed
carried its own copy for as long as the job existed.

The waveform now goes to the model down a pipe. These tests pin that it is the
same waveform - compared sample for sample against what faster-whisper's own
decoder makes of the same file - that transcription leaves nothing behind in
the job's directory, and that the copies earlier runs left are swept at startup.
"""

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import transcriber

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

HAS_FFMPEG = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is not installed")


def _make_video(path: Path, seconds: int = 2) -> Path:
    """A tiny video carrying a real AAC track, the shape a source arrives in."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size=160x120:rate=15:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


class _FakeModel:
    """Stands in for the Whisper model. Records what it was asked to listen to."""

    def __init__(self):
        self.heard = None

    def transcribe(self, audio, **kwargs):
        self.heard = audio
        info = SimpleNamespace(language="en", duration=1.0)
        return iter(()), info


@pytest.fixture
def fake_model(monkeypatch):
    model = _FakeModel()
    monkeypatch.setattr(transcriber, "_get_model", lambda: model)
    return model


# ---------- the command ----------


def test_audio_command_asks_for_mono_16k_on_stdout():
    args = transcriber.build_audio_command(Path("/tmp/source.mp4"))

    assert args[-1] == "-", "the waveform goes down a pipe, not into a file"
    assert "-vn" in args, "the video track is not decoded at all"
    assert args[args.index("-ar") + 1] == str(transcriber.SAMPLE_RATE)
    assert args[args.index("-ac") + 1] == "1"
    assert args[args.index("-f") + 1] == "s16le"
    assert "/tmp/source.mp4" in args


def test_audio_command_names_no_output_file():
    args = transcriber.build_audio_command(Path("/tmp/source.mp4"))

    assert not any(a.endswith(".wav") for a in args)


# ---------- the waveform ----------


@needs_ffmpeg
def test_waveform_matches_the_decoder_whisper_would_have_used(tmp_path):
    """The samples are the model's own decoder's, to the bit.

    faster-whisper decodes whatever it is handed - the extracted WAV before,
    the video itself if given a path. Either way this is the array the model
    listens to, so if ours differs from it the change is not a pipe, it is a
    different transcription.
    """
    from faster_whisper.audio import decode_audio

    source = _make_video(tmp_path / "source.mp4")

    ours = transcriber.load_audio(source)
    theirs = decode_audio(str(source), sampling_rate=transcriber.SAMPLE_RATE)

    assert ours.dtype == np.float32
    assert ours.shape == theirs.shape
    assert float(np.abs(ours - theirs).max()) == 0.0


@needs_ffmpeg
def test_waveform_length_follows_the_video(tmp_path):
    source = _make_video(tmp_path / "source.mp4", seconds=3)

    samples = transcriber.load_audio(source)

    assert samples.shape[0] == pytest.approx(3 * transcriber.SAMPLE_RATE, rel=0.05)
    assert float(np.abs(samples).max()) <= 1.0


def test_a_failed_decode_carries_ffmpeg_s_own_words(tmp_path):
    """The seam, not a bare CalledProcessError with nothing in it."""
    missing = tmp_path / "not-a-video.mp4"
    missing.write_bytes(b"not a video at all")

    with pytest.raises(RuntimeError) as raised:
        transcriber.load_audio(missing)

    assert "ffmpeg command failed" in str(raised.value)


# ---------- what transcription leaves behind ----------


@needs_ffmpeg
def test_transcribe_writes_nothing_beside_the_source(tmp_path, fake_model):
    """The point of the change: the job's directory is untouched."""
    source = _make_video(tmp_path / "source.mp4")
    before = {p.name for p in tmp_path.iterdir()}

    transcriber.transcribe(source)

    assert {p.name for p in tmp_path.iterdir()} == before
    assert not (tmp_path / "audio.wav").exists()


@needs_ffmpeg
def test_transcribe_hands_the_model_the_waveform(tmp_path, fake_model):
    source = _make_video(tmp_path / "source.mp4")

    transcriber.transcribe(source)

    assert isinstance(fake_model.heard, np.ndarray), (
        "a path would make the model decode the file a second time"
    )
    assert float(np.abs(fake_model.heard - transcriber.load_audio(source)).max()) == 0.0


# ---------- the copies earlier runs left ----------


def test_startup_sweeps_a_leftover_audio_file(tmp_path, monkeypatch):
    from app.config import settings
    from app.main import sweep_extracted_audio

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    job_dir = tmp_path / "jobs" / "job-1"
    job_dir.mkdir(parents=True)
    (job_dir / "audio.wav").write_bytes(b"\x00" * 1024)
    (job_dir / "source.mp4").write_bytes(b"video")
    (job_dir / "transcript.json").write_text("{}")

    removed = sweep_extracted_audio()

    assert removed == 1
    assert not (job_dir / "audio.wav").exists()
    assert (job_dir / "source.mp4").exists(), "the source is what a retry needs"
    assert (job_dir / "transcript.json").exists()


def test_startup_sweep_covers_every_job_and_is_safe_to_repeat(tmp_path, monkeypatch):
    from app.config import settings
    from app.main import sweep_extracted_audio

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    for job in ("a", "b", "c"):
        job_dir = tmp_path / "jobs" / job
        job_dir.mkdir(parents=True)
        if job != "c":
            (job_dir / "audio.wav").write_bytes(b"\x00" * 16)

    assert sweep_extracted_audio() == 2
    assert sweep_extracted_audio() == 0


def test_startup_sweep_leaves_audio_outside_a_job_directory_alone(tmp_path, monkeypatch):
    """A project's music bed is also called audio, and lives elsewhere."""
    from app.config import settings
    from app.main import sweep_extracted_audio

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    assets = tmp_path / "projects" / "p1"
    assets.mkdir(parents=True)
    (assets / "audio.wav").write_bytes(b"music")
    clips = tmp_path / "jobs" / "job-1" / "clips"
    clips.mkdir(parents=True)
    (clips / "audio.wav").write_bytes(b"not the transcriber's")

    assert sweep_extracted_audio() == 0
    assert (assets / "audio.wav").exists()
    assert (clips / "audio.wav").exists()
