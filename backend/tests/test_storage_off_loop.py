"""Moving bytes must not stop the event loop.

Uploading and downloading are blocking calls that hold their thread until the
last byte has moved. Called straight from a coroutine that thread is the event
loop, so for the whole transfer the process serves no request, answers no SSE
stream and cannot emit the pipeline's own progress events - the job looks
frozen exactly while it is working hardest, and a source video is allowed to be
two gigabytes.

These tests pin the property three ways: every transfer the render path makes
happens on some other thread, so does the download stage's move of the source
video, and a slow transfer leaves the loop free to run other coroutines
meanwhile.
"""

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.clip_renderer import RenderDeps, RenderRequest, render_clip
from app.services.storage import download_in_thread, upload_in_thread


class _ThreadRecordingStorage:
    """Records which thread each transfer ran on, and copies bytes like the real thing."""

    def __init__(self):
        self.threads: list[tuple[str, str]] = []
        self._store: dict[str, bytes] = {}

    def upload(self, local_path, key):
        self.threads.append(("upload", threading.current_thread().name))
        self._store[key] = Path(local_path).read_bytes()

    def download(self, key, local_path):
        self.threads.append(("download", threading.current_thread().name))
        if key in self._store and not Path(local_path).exists():
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)
            Path(local_path).write_bytes(self._store[key])


class _SlowStorage:
    """A transfer that takes a measurable amount of wall-clock time."""

    def __init__(self, seconds: float):
        self.seconds = seconds

    def upload(self, local_path, key):
        threading.Event().wait(self.seconds)

    def download(self, key, local_path):
        threading.Event().wait(self.seconds)


class _FakeFfmpeg:
    """extractor / cropper / captioner / merger / exporter stand-in."""

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path

    def extract_clip(self, source, start, end, output):
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        return self._touch(output_path)


async def _run_in_thread(func, *args):
    return func(*args)


def _deps(storage):
    svc = _FakeFfmpeg()
    return RenderDeps(
        extractor=svc, cropper=svc, captioner=svc, merger=svc,
        audio_mixer=svc, overlay=svc, exporter=svc,
        run_in_thread=_run_in_thread,
        storage_backend_factory=lambda: storage,
        session_maker=None,
        data_dir=Path("/tmp"),
    )


def _request(tmp_path, **overrides):
    base = dict(
        job_id="job1",
        name="clip_001",
        clips_dir=tmp_path,
        source_video=tmp_path / "source.mp4",
        segments=[(0.0, 5.0)],
        platforms=["instagram", "tiktok"],
        transcript=SimpleNamespace(get_words_in_range=lambda s, e: []),
        caption_enabled=True,
    )
    base.update(overrides)
    return RenderRequest(**base)


@pytest.mark.asyncio
async def test_upload_and_download_run_off_the_event_loop_thread(tmp_path):
    storage = _ThreadRecordingStorage()
    source = tmp_path / "a.mp4"
    source.write_bytes(b"bytes")
    loop_thread = threading.current_thread().name

    await upload_in_thread(storage, source, "k")
    await download_in_thread(storage, "k", tmp_path / "b.mp4")

    assert [kind for kind, _ in storage.threads] == ["upload", "download"]
    assert all(name != loop_thread for _, name in storage.threads)
    # The transfer still happened - threading it must not turn it into a no-op.
    assert (tmp_path / "b.mp4").read_bytes() == b"bytes"


@pytest.mark.asyncio
async def test_render_makes_every_transfer_off_the_loop(tmp_path):
    """The renderer uploads the edit base, the body, the preview and each
    export. Every one of those is a video-sized transfer, so not one of them
    may run on the loop."""
    storage = _ThreadRecordingStorage()
    loop_thread = threading.current_thread().name

    await render_clip(_deps(storage), _request(tmp_path))

    assert len(storage.threads) >= 4  # cropped, captioned, preview, 2 exports
    assert all(name != loop_thread for _, name in storage.threads)


@pytest.mark.asyncio
async def test_the_source_video_is_moved_off_the_loop(tmp_path):
    """The source video is the largest file the app moves - up to the two
    gigabytes an upload is allowed to be. The download stage both looks for one
    already in the store and puts the freshly downloaded one there, and neither
    may happen on the loop."""
    from app.services.pipeline import DownloadStage, PipelineContext, PipelineDeps

    storage = _ThreadRecordingStorage()
    loop_thread = threading.current_thread().name

    def download_video(source, video_path, job_id):
        Path(video_path).write_bytes(b"downloaded video")
        return video_path, "A title", 16

    class _NullSessionMaker:
        """A session that finds no rows, so the stage's status saves are inert."""

        def __call__(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, statement):
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        async def commit(self):
            return None

    deps = PipelineDeps(
        downloader=SimpleNamespace(download_video=download_video),
        transcriber=None, analyzer=None, extractor=None, cropper=None,
        captioner=None, audio_mixer=None, overlay=None, exporter=None, merger=None,
        run_in_thread=_run_in_thread,
        run_transcription_in_thread=_run_in_thread,
        storage_backend_factory=lambda: storage,
        session_maker=_NullSessionMaker(),
        publish=lambda *a, **k: None,
        data_dir=tmp_path,
    )
    ctx = PipelineContext.for_job("job1", "https://example.com/v", deps)

    await DownloadStage().run(ctx)

    assert [kind for kind, _ in storage.threads] == ["download", "upload"]
    assert all(name != loop_thread for _, name in storage.threads)


@pytest.mark.asyncio
async def test_a_slow_transfer_leaves_the_loop_free(tmp_path):
    """The point of threading the transfer: other coroutines keep running while
    the bytes move. Blocking the loop instead, the ticker would not tick once."""
    source = tmp_path / "a.mp4"
    source.write_bytes(b"bytes")
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    try:
        await upload_in_thread(_SlowStorage(0.3), source, "k")
    finally:
        task.cancel()

    assert ticks >= 5
