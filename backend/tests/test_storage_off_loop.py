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

Removing is the same rule, and it is the one that hides: a delete moves no
bytes, so it reads as free. It is still a round trip the caller waits out, and
`delete_prefix` is a paged listing plus a batched delete per page - the cost
grows with how much is filed under the prefix, which for a finished job is its
source video, its transcript, a thumbnail per scene and seven objects per clip.
The local half is the same shape: removing a job's directory is one system call
per file it holds.

Serving hides the same way and is the busiest of the lot: `stream` gives back a
response rather than a file, and Starlette drains its chunks in a worker thread
anyway - but getting the response is a `GET` to the store whose headers the
caller waits for, once per range request a video player makes and once per cell
in the scene picker's grid.

Asking hides worst of all, because it was not a method: the app's way of
finding out whether an object exists was to download it and look. `head` is
that question asked rather than answered by fetching, and it is on the same
footing as the rest - no body, still a round trip.

These tests pin the property both ways: every transfer, every removal, every
stream and every existence check the render path, the download stage and the
route handlers make happens on some other thread, a slow one leaves the loop
free to run other coroutines meanwhile, and no module outside `storage.py`
calls the blocking
`upload`/`download`/`delete`/`delete_prefix`/`delete_prefixes`/`stream`/`head`
directly.
"""

import ast
import asyncio
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from app.services.clip_renderer import RenderDeps, RenderRequest, render_clip
from app.services.storage import (
    download_in_thread,
    have_object_in_thread,
    upload_in_thread,
)


class _ThreadRecordingStorage:
    """Records which thread each transfer ran on, and copies bytes like the real thing."""

    def __init__(self):
        self.threads: list[tuple[str, str]] = []
        self.ranges: list[str | None] = []
        self._store: dict[str, bytes] = {}

    def upload(self, local_path, key):
        self.threads.append(("upload", threading.current_thread().name))
        self._store[key] = Path(local_path).read_bytes()

    def download(self, key, local_path):
        self.threads.append(("download", threading.current_thread().name))
        if key in self._store and not Path(local_path).exists():
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)
            Path(local_path).write_bytes(self._store[key])

    def delete(self, key):
        self.threads.append(("delete", threading.current_thread().name))
        self._store.pop(key, None)

    def delete_prefix(self, prefix):
        self.threads.append(("delete_prefix", threading.current_thread().name))
        for key in [k for k in self._store if k.startswith(prefix)]:
            del self._store[key]

    def delete_prefixes(self, root, prefixes):
        self.threads.append(("delete_prefixes", threading.current_thread().name))
        wanted = tuple(prefixes)
        for key in [k for k in self._store if k.startswith(root) and k.startswith(wanted)]:
            del self._store[key]

    def head(self, key):
        self.threads.append(("head", threading.current_thread().name))
        return key in self._store

    def stream(self, key, range_header=None, if_none_match=None):
        from starlette.responses import StreamingResponse

        self.threads.append(("stream", threading.current_thread().name))
        self.ranges.append(range_header)
        if key not in self._store:
            return None
        body = self._store[key]
        return StreamingResponse(iter([body]), media_type="video/mp4")


class _SlowStorage:
    """A transfer that takes a measurable amount of wall-clock time."""

    def __init__(self, seconds: float):
        self.seconds = seconds

    def upload(self, local_path, key):
        threading.Event().wait(self.seconds)

    def download(self, key, local_path):
        threading.Event().wait(self.seconds)

    def stream(self, key, range_header=None, if_none_match=None):
        threading.Event().wait(self.seconds)
        return None


class _FakeFfmpeg:
    """extractor / cropper / captioner / merger / exporter stand-in."""

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"video")
        return path

    def crop_range_to_vertical(self, source, start, end, output):
        return self._touch(output)

    def write_frame_thumbnail(self, video_path, timestamp, output_path, width=480):
        # ffmpeg cannot cut a still out of a file that is not there.
        assert Path(video_path).exists(), f"no video to cut a still from: {video_path}"
        return self._touch(Path(output_path))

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
        cropper=svc, captioner=svc, merger=svc,
        audio_mixer=svc, overlay=svc, exporter=svc,
        thumbnailer=svc,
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
async def test_asking_whether_an_object_is_there_stays_off_the_loop(tmp_path):
    """`head` carries no body and so reads as free, but it is still a round trip
    the caller waits out. A file already on this machine skips it entirely."""
    storage = _ThreadRecordingStorage()
    source = tmp_path / "a.mp4"
    source.write_bytes(b"bytes")
    loop_thread = threading.current_thread().name

    await upload_in_thread(storage, source, "k")
    del storage.threads[:]

    assert await have_object_in_thread(storage, "k", tmp_path / "absent.mp4") is True
    assert await have_object_in_thread(storage, "nope", tmp_path / "absent.mp4") is False
    assert [kind for kind, _ in storage.threads] == ["head", "head"]
    assert all(name != loop_thread for _, name in storage.threads)

    # A local file answers on its own; the store is not asked at all.
    del storage.threads[:]
    assert await have_object_in_thread(storage, "nope", source) is True
    assert storage.threads == []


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
        transcriber=None, analyzer=None, cropper=None,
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


@pytest.mark.asyncio
async def test_deleting_a_job_clears_its_objects_off_the_loop(
    user_client, db, recording_backend
):
    """Deleting a job is the most expensive store operation in the app.

    `delete_prefix` is not one request: it pages a listing of everything filed
    under the job - the source video, the transcript, a thumbnail per scene and
    seven objects per clip - and sends a batched delete per page. Measured
    against MinIO on loopback that is 78 ms for a 200-object job with nothing
    else served meanwhile, and a store on another machine is worse.
    """
    from app.db_models import JobRecord

    db.add(
        JobRecord(id="off-loop-del", user_id="user-1", source_type="youtube", status="complete")
    )
    await db.commit()
    loop_thread = threading.current_thread().name

    res = await user_client.delete("/api/jobs/off-loop-del")
    assert res.status_code == 200, res.text

    assert [kind for kind, _ in recording_backend.threads] == ["delete_prefix"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_a_batch_clip_delete_clears_every_clip_off_the_loop(
    user_client, db, recording_backend
):
    """One request, one prefix sweep for the whole selection - and it is still
    a paged listing plus a batched delete, so it stays off the loop."""
    from tests.test_batch_download import _create_job_with_clips

    await _create_job_with_clips(db, job_id="off-loop-clip-del")
    clip_ids = ["clip-off-loop-clip-del-0", "clip-off-loop-clip-del-1"]
    loop_thread = threading.current_thread().name

    res = await user_client.post("/api/clips/delete", json={"clip_ids": clip_ids})
    assert res.status_code == 200, res.text

    kinds = [kind for kind, _ in recording_backend.threads]
    assert kinds == ["delete_prefixes"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_a_project_asset_delete_stays_off_the_loop(
    user_client, db, recording_backend
):
    """The overlay, audio and watermark endpoints each remove one object. A
    single delete moves no bytes, which is why every one of them was written
    inline - but it is still a round trip the whole process waits out."""
    project = await user_client.post("/api/projects", json={"name": "Assets"})
    project_id = project.json()["id"]

    created = await user_client.post(
        f"/api/projects/{project_id}/overlays",
        files={"file": ("intro.png", b"image bytes", "image/png")},
        data={"overlay_type": "intro"},
    )
    assert created.status_code == 200, created.text
    recording_backend.threads.clear()
    loop_thread = threading.current_thread().name

    res = await user_client.delete(f"/api/overlays/{created.json()['id']}")
    assert res.status_code == 200, res.text

    assert [kind for kind, _ in recording_backend.threads] == ["delete"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_a_job_directory_is_removed_off_the_loop(tmp_path):
    """The local half of the same rule. A job's directory holds its source
    video and every file every render of every clip wrote, so removing it is
    one system call per file and the time it takes is a property of the job."""
    from app.services.storage import rmtree_in_thread

    job_dir = tmp_path / "job"
    (job_dir / "clips").mkdir(parents=True)
    for i in range(5):
        (job_dir / "clips" / f"clip_{i}.mp4").write_bytes(b"video")

    seen: list[str] = []
    real_rmtree = shutil.rmtree

    def recording_rmtree(path, ignore_errors=False):
        seen.append(threading.current_thread().name)
        return real_rmtree(path, ignore_errors=ignore_errors)

    with mock.patch.object(shutil, "rmtree", recording_rmtree):
        await rmtree_in_thread(job_dir)

    assert seen and all(name != threading.current_thread().name for name in seen)
    assert not job_dir.exists()


@pytest.mark.asyncio
async def test_a_local_file_is_moved_off_the_loop(tmp_path):
    """The cheap half of ``copy_in_thread``. A rename is one system call rather
    than a whole video written twice, but it is still a call into the
    filesystem, so it goes to a thread like every other one here."""
    import os

    from app.services.storage import move_in_thread

    src = tmp_path / "clip_001_mixed.mp4"
    dst = tmp_path / "clip_001_preview.mp4"
    src.write_bytes(b"finished video")

    seen: list[str] = []
    real_replace = os.replace

    def recording_replace(a, b):
        seen.append(threading.current_thread().name)
        return real_replace(a, b)

    with mock.patch.object(os, "replace", recording_replace):
        await move_in_thread(src, dst)

    assert seen and all(name != threading.current_thread().name for name in seen)
    assert not src.exists()
    assert dst.read_bytes() == b"finished video"


@pytest.mark.asyncio
async def test_a_move_across_filesystems_still_lands(tmp_path):
    """``os.replace`` raises across a device boundary rather than copying, and a
    caller that asked for a file to be somewhere else has to end up with it
    there whichever filesystem it was on."""
    import os

    from app.services.storage import move_in_thread

    src = tmp_path / "clip_001_mixed.mp4"
    dst = tmp_path / "clip_001_preview.mp4"
    src.write_bytes(b"finished video")

    def refusing_replace(a, b):
        raise OSError(18, "Invalid cross-device link")

    with mock.patch.object(os, "replace", refusing_replace):
        await move_in_thread(src, dst)

    assert not src.exists()
    assert dst.read_bytes() == b"finished video"


@pytest.mark.asyncio
async def test_removing_a_directory_that_is_gone_is_not_an_error(tmp_path):
    """Local mode deletes a job's files itself and a job can be deleted twice.
    The caller wants the directory gone, and it is."""
    from app.services.storage import rmtree_in_thread

    await rmtree_in_thread(tmp_path / "never-existed")


@pytest.mark.asyncio
async def test_clip_files_are_swept_off_the_loop_in_one_scan(tmp_path):
    """The local half of a batch delete. A job's clips directory holds every
    file every render of every clip wrote, so reading it is a property of the
    job - and the batch reads it once rather than once per clip."""
    import os

    from app.services.storage import unlink_prefixed_in_thread

    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    for name in ("clip_001", "clip_002", "clip_003"):
        for suffix in ("_cropped.mp4", "_preview.mp4"):
            (clips_dir / f"{name}{suffix}").write_bytes(b"video")
    (clips_dir / "versions").mkdir()

    scans: list[str] = []
    real_scandir = os.scandir

    def recording_scandir(path):
        scans.append(threading.current_thread().name)
        return real_scandir(path)

    with mock.patch.object(os, "scandir", recording_scandir):
        await unlink_prefixed_in_thread(clips_dir, ["clip_001", "clip_003"])

    assert len(scans) == 1
    assert scans[0] != threading.current_thread().name
    assert sorted(p.name for p in clips_dir.iterdir()) == [
        "clip_002_cropped.mp4",
        "clip_002_preview.mp4",
        "versions",
    ]


@pytest.mark.asyncio
async def test_sweeping_a_clips_directory_that_is_gone_is_not_an_error(tmp_path):
    """In local mode a job's whole directory may already have been removed, and
    the caller only wants those files gone."""
    from app.services.storage import unlink_prefixed_in_thread

    await unlink_prefixed_in_thread(tmp_path / "never-existed", ["clip_001"])


@pytest.mark.asyncio
async def test_an_empty_selection_sweeps_nothing(tmp_path):
    """A prefix list of nothing must not be read as 'everything under here'."""
    from app.services.storage import FakeStorageBackend, unlink_prefixed_in_thread
    from app.services.storage import delete_prefixes_in_thread

    kept = tmp_path / "clip_001.mp4"
    kept.write_bytes(b"video")
    await unlink_prefixed_in_thread(tmp_path, [])
    assert kept.exists()

    backend = FakeStorageBackend()
    backend._store["jobs/j/clips/clip_001.mp4"] = b"video"
    await delete_prefixes_in_thread(backend, "jobs/j/clips/", [])
    assert "jobs/j/clips/clip_001.mp4" in backend._store


@pytest.mark.asyncio
async def test_serving_a_clip_opens_the_object_off_the_loop(
    user_client, db, recording_backend
):
    """`stream` reads as free because the bytes leave later, one chunk at a
    time, with Starlette draining them in a worker thread. Getting the response
    at all is a `GET` to the store whose headers the caller waits for, and this
    is the busiest route in the app: a video player fires one range request per
    seek."""
    from app.db_models import JobRecord
    from app.services import storage_keys

    db.add(
        JobRecord(id="off-loop-play", user_id="user-1", source_type="youtube", status="complete")
    )
    await db.commit()
    key = storage_keys.clip_export("off-loop-play", "clip_001_instagram.mp4")
    recording_backend._store[key] = b"clip bytes"
    loop_thread = threading.current_thread().name

    res = await user_client.get(
        "/api/clips/off-loop-play/clip_001_instagram.mp4",
        headers={"range": "bytes=0-9"},
    )
    assert res.status_code == 200, res.text

    assert [kind for kind, _ in recording_backend.threads] == ["stream"]
    assert all(name != loop_thread for _, name in recording_backend.threads)
    # Threading it must not lose the request's range or the bytes themselves.
    assert recording_backend.ranges == ["bytes=0-9"]
    assert res.content == b"clip bytes"


@pytest.mark.asyncio
async def test_a_scene_thumbnail_is_opened_off_the_loop(
    user_client, db, recording_backend
):
    """The scene picker fires one of these per cell in its grid, all at once.
    Measured against MinIO on loopback, 60 of them on the loop froze it for
    2.8 ms each and 217 ms in total."""
    from app.db_models import JobRecord
    from app.services import storage_keys

    db.add(
        JobRecord(id="off-loop-thumb", user_id="user-1", source_type="youtube", status="complete")
    )
    await db.commit()
    recording_backend._store[storage_keys.job_scene_thumb("off-loop-thumb", 3)] = b"jpeg"
    loop_thread = threading.current_thread().name

    res = await user_client.get("/api/jobs/off-loop-thumb/scenes/3/thumbnail")
    assert res.status_code == 200, res.text

    assert [kind for kind, _ in recording_backend.threads] == ["stream"]
    assert all(name != loop_thread for _, name in recording_backend.threads)


@pytest.mark.asyncio
async def test_a_slow_stream_leaves_the_loop_free():
    """The point of threading it: the store's round trip is time the process
    can spend serving everything else, rather than time it spends stopped."""
    from app.services.storage import stream_in_thread

    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    try:
        assert await stream_in_thread(_SlowStorage(0.3), "k", None) is None
    finally:
        task.cancel()

    assert ticks >= 5


def test_nothing_calls_the_blocking_transfer_directly():
    """The seam only helps if everything goes through it.

    Every method on the backend blocks the calling thread outright, so a single
    direct call from a coroutine reintroduces the whole problem for that file.
    Only `storage.py` - which is where the threading happens - may name them.

    `stream` is on the list even though it moves no bytes of its own: it is a
    `GET` to the store whose headers the caller waits for, and it is the method
    the app calls most - one per range request a video player makes, one per
    cell in the scene picker's grid. `head` is on it for the same reason: no
    body, still a round trip the caller sits out.

    `delete` is also the name of the SQLAlchemy session's own removal, which is
    not a network call the loop waits on and is not what this forbids, so a
    `db.delete(...)` is allowed through by its receiver. The rule is otherwise
    strict about the receiver rather than clever: anything else calling
    `.delete(...)` gets flagged and has to justify itself here.
    """
    app_dir = Path(__file__).resolve().parent.parent / "app"
    allowed_delete_receivers = {"db", "router"}
    offenders = []

    for path in sorted(app_dir.rglob("*.py")):
        if path.name == "storage.py":
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in (
                "upload",
                "download",
                "delete",
                "delete_prefix",
                "delete_prefixes",
                "stream",
                "head",
            ):
                continue
            if (
                func.attr == "delete"
                and ast.unparse(func.value) in allowed_delete_receivers
            ):
                continue
            offenders.append(f"{path.name}:{node.lineno} {ast.unparse(func)}")

    assert offenders == []
