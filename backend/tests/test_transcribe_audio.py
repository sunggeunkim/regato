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

from app.services import ffmpeg_utils, transcriber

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


# ---------- how many copies of it exist ----------
#
# The waveform is the largest thing this app builds in memory: an hour of speech
# is 220 MB of float32. Capturing the whole of ffmpeg's output holds it as bytes
# and then again as floats, and scaling with `/` rather than in place makes a
# third - measured on an hour, the process grew 550.0 MB that way against
# 225.9 MB this way, of which 219.7 MB is the samples themselves.
#
# A peak-memory assertion would be flaky in CI, so what is pinned here is the
# property that produces it: the samples arrive in pieces, they are scaled into
# one allocation, and what comes back is a view of that allocation rather than a
# join of anything.


@needs_ffmpeg
def test_the_waveform_is_never_copied(tmp_path):
    source = _make_video(tmp_path / "source.mp4", seconds=3)

    samples = transcriber.load_audio(source)

    assert samples.base is not None, (
        "a fresh array here means the samples were joined or converted whole; "
        "a view means they were scaled into the one allocation they arrived in"
    )


@needs_ffmpeg
def test_the_decode_is_read_in_pieces_rather_than_captured_whole(tmp_path, monkeypatch):
    """More than one chunk, and none of them kept by the seam."""
    source = _make_video(tmp_path / "source.mp4", seconds=3)
    sizes = []

    real_feed = transcriber._Waveform.feed

    def counting_feed(self, chunk):
        sizes.append(len(chunk))
        return real_feed(self, chunk)

    monkeypatch.setattr(transcriber._Waveform, "feed", counting_feed)
    monkeypatch.setattr(ffmpeg_utils, "STDOUT_CHUNK_SIZE", 4096)

    samples = transcriber.load_audio(source)

    assert len(sizes) > 1, "the whole output arrived in one piece"
    assert max(sizes) <= 4096
    assert sum(sizes) == samples.nbytes // 2, "every byte of the stream was used"


def test_chunk_boundaries_need_not_fall_on_samples():
    """A read can split a 16-bit sample in half, and often does."""
    raw = np.arange(-2000, 2000, dtype=np.int16).tobytes()
    whole = transcriber._Waveform(len(raw) // 2)
    whole.feed(raw)

    pieces = transcriber._Waveform(len(raw) // 2)
    for start in range(0, len(raw), 333):  # odd, so most splits land mid-sample
        pieces.feed(raw[start : start + 333])

    assert np.array_equal(pieces.result(), whole.result())
    assert np.array_equal(
        whole.result(), np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    )


def test_audio_longer_than_the_container_claims_still_arrives_whole():
    """The one case the single allocation cannot serve, and it is not lost.

    A container's duration is a header field; the audio it holds need not agree
    with it to the sample. What runs past the allocation is joined on at the end,
    which is a copy - for the file that earns it rather than for every file.
    """
    raw = np.arange(-500, 500, dtype=np.int16).tobytes()

    short = transcriber._Waveform(10)  # room for 10 of the 1000 samples
    short.feed(raw)

    assert np.array_equal(
        short.result(), np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    )
    assert short.result().base is None, "the overflow path does join, and says so"


def test_an_unreadable_duration_still_yields_every_sample():
    """No capacity at all is the honest fallback for a file that will not probe."""
    raw = np.arange(-100, 100, dtype=np.int16).tobytes()

    nothing = transcriber._Waveform(0)
    nothing.feed(raw)

    assert np.array_equal(
        nothing.result(), np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    )


# ---------- the streaming seam itself ----------


def test_stream_seam_hands_over_every_byte_in_order(tmp_path):
    """The counterpart of run_ffmpeg for a command whose output is the data."""
    chunks = []
    ffmpeg_utils.stream_ffmpeg_stdout(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
         "-f", "s16le", "-ar", "8000", "-ac", "1", "-"],
        chunks.append,
        chunk_size=4096,
    )

    assert len(chunks) > 1
    assert len(b"".join(chunks)) == 8000 * 2


def test_stream_seam_raises_with_ffmpeg_s_stderr(tmp_path):
    missing = tmp_path / "nope.mp4"
    missing.write_bytes(b"not a video")

    with pytest.raises(RuntimeError) as raised:
        ffmpeg_utils.stream_ffmpeg_stdout(
            transcriber.build_audio_command(missing), lambda chunk: None
        )

    assert "ffmpeg command failed" in str(raised.value)
    assert "nope.mp4" in str(raised.value), "ffmpeg's own words, not ours"


def test_stream_seam_does_not_deadlock_on_a_talkative_ffmpeg():
    """Why stderr goes to a file rather than to a second pipe.

    A caller draining only stdout stops the moment ffmpeg fills the stderr pipe
    it is not reading, and neither side ever moves again. ``-v debug`` over a
    hundred thousand samples is far more stderr than a 64 KB pipe holds.
    """
    total = 0

    def count(chunk):
        nonlocal total
        total += len(chunk)

    ffmpeg_utils.stream_ffmpeg_stdout(
        ["ffmpeg", "-v", "debug", "-f", "lavfi", "-i", "sine=duration=5",
         "-f", "s16le", "-ar", "16000", "-ac", "1", "-"],
        count,
        chunk_size=4096,
    )

    assert total == 5 * 16000 * 2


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
