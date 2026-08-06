"""Moving bytes must not stop the event loop.

Uploading and downloading are blocking calls that hold their thread until the
last byte has moved. Called straight from a coroutine that thread is the event
loop, so for the whole transfer the process serves no request, answers no SSE
stream and cannot emit the pipeline's own progress events - the job looks
frozen exactly while it is working hardest, and a source video is allowed to be
two gigabytes.

The rule holds for a request just as much as for a background job. A route
handler is a coroutine on the same loop, so an endpoint that stores an uploaded
video or pulls a clip back down stops the process exactly the same way - and
those endpoints move the same files.

These tests pin the property both ways: every transfer the render path, the
download stage and the route handlers make happens on some other thread, a slow
transfer leaves the loop free to run other coroutines meanwhile, and no module
outside `storage.py` calls the blocking `upload`/`download` directly.
"""

import ast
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
    """extractor / cropper / captioner / merger / exporter stand-in.

    Every stage demands its input video the way ffmpeg does: a real encode of a
    file that is not there fails, so a stub that writes its output regardless
    would pass a render whose stages were handed nothing.
    """

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path

    def _require(self, path) -> Path:
        assert Path(path).exists(), f"stage input is missing: {path}"
        return Path(path)

    def extract_clip(self, source, start, end, output):
        self._require(source)
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        self._require(input_path)
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self._require(video_path)
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        for path in paths:
            self._require(path)
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self._require(input_path)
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
    source_video = tmp_path / "source.mp4"
    source_video.write_bytes(b"video")
    base = dict(
        job_id="job1",
        name="clip_001",
        clips_dir=tmp_path,
        source_video=source_video,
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


@pytest.fixture
def recording_backend():
    """Make every `get_storage_backend()` in the process hand back a recorder.

    The route handlers reach the store through that one function, so replacing
    the singleton behind it covers all of them at once. The autouse
    `_reset_storage_backend_singleton` fixture puts it back afterwards.
    """
    from app.services import storage

    recorder = _ThreadRecordingStorage()
    storage._backend_instance = recorder
    return recorder


@pytest.mark.asyncio
async def test_an_upload_endpoint_stores_the_video_off_the_loop(
    user_client, recording_backend
):
    """The largest transfer in the app happens in a request, not a job: POST
    /api/jobs hands the store a file that is allowed to be two gigabytes."""
    project = await user_client.post("/api/projects", json={"name": "Off loop"})
    assert project.status_code in (200, 201), project.text
    loop_thread = threading.current_thread().name

    res = await user_client.post(
        "/api/jobs",
        data={"project_id": project.json()["id"]},
        files={"file": ("video.mp4", b"video bytes", "video/mp4")},
    )
    assert res.status_code == 200, res.text

    assert [kind for kind, _ in recording_backend.threads] == ["upload"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_a_batch_download_pulls_every_export_off_the_loop(
    user_client, db, recording_backend
):
    """One request, one transfer per export - four videos here. On the loop
    that is four whole-file waits with nothing else served in between."""
    from tests.test_batch_download import _create_job_with_clips

    await _create_job_with_clips(db, job_id="off-loop-batch")
    loop_thread = threading.current_thread().name

    res = await user_client.get("/api/jobs/off-loop-batch/download")
    assert res.status_code == 200

    kinds = [kind for kind, _ in recording_backend.threads]
    assert kinds == ["download"] * 4
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_reading_and_writing_a_transcript_stays_off_the_loop(
    user_client, db, recording_backend
):
    from app.config import settings
    from app.db_models import JobRecord

    db.add(
        JobRecord(
            id="off-loop-tx",
            user_id="user-1",
            source_type="youtube",
            status="complete",
        )
    )
    await db.commit()

    transcript_path = settings.data_dir / "jobs" / "off-loop-tx" / "transcript.json"
    transcript_path.parent.mkdir(parents=True, exist_ok=True)
    transcript_path.write_text('{"segments": []}')

    loop_thread = threading.current_thread().name

    assert (await user_client.get("/api/jobs/off-loop-tx/transcript")).status_code == 200
    res = await user_client.patch(
        "/api/jobs/off-loop-tx/transcript",
        json={"segments": [{"start": 0.0, "end": 1.0, "text": "hi"}]},
    )
    assert res.status_code == 200

    assert [kind for kind, _ in recording_backend.threads] == ["download", "upload"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


BLOCKING_TRANSFERS = ("upload", "download")


def _blocking_transfer_offenders(tree: ast.AST, label: str) -> list[str]:
    """Every mention of a blocking transfer method in one parsed module.

    It matches the *name* wherever it appears, rather than only in the function
    position of a call. Handing the method somewhere else to be called later
    blocks exactly the same thread when it finally runs, and that shape is not
    hypothetical - it is what the route layer looked like before this change:
    ``run_in_thread(get_storage_backend().download, key, path)``. There the
    outer call's own function is a plain name, so a check that only reads
    ``Call.func`` walks straight past the ``.download`` sitting in its
    arguments.

    ``getattr(backend, "download")`` names the method just as plainly and
    produces no ``Attribute`` node at all, so it is read too. Only a literal
    name can be: ``getattr(backend, method)`` is beyond what reading the source
    can answer, and a guard is worth having for the honest mistakes rather than
    against someone determined to get round it.
    """
    return [
        f"{label}:{node.lineno} {ast.unparse(node)}"
        for node, name in _methods_named(tree)
        if name in BLOCKING_TRANSFERS
    ]


def _methods_named(tree: ast.AST):
    """Yield ``(node, method_name)`` for every place a method is named."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            yield node, node.attr
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            yield node, node.args[1].value


def test_nothing_names_the_blocking_transfer_directly():
    """The seam only helps if everything goes through it.

    `upload`/`download` on a backend block the calling thread outright, so a
    single direct call from a coroutine reintroduces the whole problem for that
    file. Only `storage.py` - which is where the threading happens - may name
    them.
    """
    app_dir = Path(__file__).resolve().parent.parent / "app"
    offenders = []

    for path in sorted(app_dir.rglob("*.py")):
        if path.name == "storage.py":
            continue
        offenders += _blocking_transfer_offenders(ast.parse(path.read_text()), path.name)

    assert offenders == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("backend.download(key, path)", id="called outright"),
        pytest.param(
            "run_in_thread(get_storage_backend().download, key, path)",
            id="handed to something else to call",
        ),
        pytest.param("fetch = backend.download", id="bound to a name first"),
        pytest.param("await asyncio.to_thread(backend.upload, path, key)", id="threaded by hand"),
        pytest.param("callbacks = {'put': backend.upload}", id="stored in a structure"),
        pytest.param('getattr(backend, "download")(key, path)', id="reached by getattr"),
    ],
)
def test_the_guard_catches_every_way_of_naming_a_blocking_transfer(source):
    """A guard that only reads the function position of a call is not a guard.

    Every one of these blocks the thread it eventually runs on, and all but the
    first hide the method somewhere other than where a call's own function
    lives. The second is not invented: it is the shape the route layer used
    before this change.
    """
    tree = ast.parse(f"async def f():\n    {source}\n")

    assert _blocking_transfer_offenders(tree, "sample.py") != []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("results.uploaded = True", id="a different name"),
        pytest.param("downloads = []", id="a bare name, not an attribute"),
        pytest.param("form.upload_field.clear()", id="a name that merely contains it"),
        pytest.param('getattr(backend, "stream")(key)', id="getattr for a method not on the list"),
    ],
)
def test_the_guard_leaves_unrelated_names_alone(source):
    """The other half: matching on a method name is blunt, so it has to be
    blunt in only one direction. A guard that fires on anything shaped a bit
    like a transfer gets switched off by the first person it inconveniences."""
    tree = ast.parse(source)

    assert _blocking_transfer_offenders(tree, "sample.py") == []
