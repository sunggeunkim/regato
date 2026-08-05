"""An upload is written as it arrives, not gathered up in memory first.

`await file.read()` answers with the whole upload as one bytes object, so a
request costs the process as much memory as the file is long - and the files
this app receives are videos, music beds and intro cards, with a two gigabyte
ceiling. The write that followed was worse than the memory: `write_bytes` holds
its thread until the last byte is on disk, and on a coroutine that thread is the
event loop, so nothing else is served for the whole of it.

These tests pin what `stream_upload_to_disk` guarantees instead: the bytes land
intact, only a chunk of them is ever held, the writing happens on some other
thread, the size limit is enforced before the rest of the body is read, and a
refused upload leaves nothing on disk. The route tests pin that the three
project-asset endpoints - overlay, audio track, watermark - go through it, which
also gives them the size limit they never had.
"""

import ast
import asyncio
import threading
import tracemalloc
from pathlib import Path

import pytest

from app.config import settings
from app.db_models import Project
from app.services.upload_io import (
    CHUNK_SIZE,
    UploadTooLargeError,
    stream_upload_to_disk,
)

ROUTES_DIR = Path(__file__).resolve().parents[1] / "app" / "routes"


class _FakeUpload:
    """Answers reads the way starlette's UploadFile does, in requested sizes."""

    def __init__(self, payload: bytes):
        self._payload = payload
        self._offset = 0
        self.bytes_read = 0

    async def read(self, size: int = -1) -> bytes:
        end = len(self._payload) if size < 0 else self._offset + size
        chunk = self._payload[self._offset:end]
        self._offset = end
        self.bytes_read += len(chunk)
        return chunk


class _RecordingDestination:
    """A destination that remembers which thread each write ran on.

    `stream_upload_to_disk` only ever asks a destination to open, write, close
    and unlink, so standing in for a Path here needs nothing more.
    """

    def __init__(self):
        self.threads: list[str] = []
        self.data = bytearray()
        self.unlinked = False

    def open(self, mode):
        self.threads.append(f"open:{threading.current_thread().name}")
        return self

    def write(self, chunk):
        self.threads.append(f"write:{threading.current_thread().name}")
        self.data += chunk

    def close(self):
        self.threads.append(f"close:{threading.current_thread().name}")

    def unlink(self, missing_ok=False):
        self.unlinked = True


@pytest.mark.asyncio
async def test_upload_lands_on_disk_intact(tmp_path):
    payload = b"video bytes " * 100_000
    destination = tmp_path / "source.mp4"

    written = await stream_upload_to_disk(_FakeUpload(payload), destination, 10**9)

    assert written == len(payload)
    assert destination.read_bytes() == payload


@pytest.mark.asyncio
async def test_only_a_chunk_is_ever_in_memory(tmp_path):
    """Twenty chunks of upload, and the peak stays near one chunk."""
    payload = b"m" * (CHUNK_SIZE * 20)
    destination = tmp_path / "big.mp4"

    tracemalloc.start()
    written = await stream_upload_to_disk(_FakeUpload(payload), destination, 10**9)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert written == CHUNK_SIZE * 20
    # Headroom for the chunk in hand and the slice that produced it.
    assert peak < 3 * CHUNK_SIZE


@pytest.mark.asyncio
async def test_the_writing_happens_off_the_loop_thread():
    loop_thread = threading.current_thread().name
    destination = _RecordingDestination()

    await stream_upload_to_disk(
        _FakeUpload(b"x" * (CHUNK_SIZE * 3)), destination, 10**9
    )

    assert destination.data == b"x" * (CHUNK_SIZE * 3)
    assert destination.threads, "nothing was written"
    assert all(not step.endswith(f":{loop_thread}") for step in destination.threads), (
        f"disk work ran on the event loop: {destination.threads}"
    )


@pytest.mark.asyncio
async def test_the_loop_keeps_ticking_while_an_upload_lands(tmp_path):
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0)
            ticks += 1

    ticker = asyncio.create_task(tick())
    await stream_upload_to_disk(
        _FakeUpload(b"q" * (CHUNK_SIZE * 8)), tmp_path / "chunky.mp4", 10**9
    )
    ticker.cancel()

    assert ticks > 0


@pytest.mark.asyncio
async def test_on_chunk_sees_every_byte_in_order(tmp_path):
    """The hook is how the source digest is taken without a second read."""
    payload = bytes(range(256)) * 20_000
    seen = bytearray()

    await stream_upload_to_disk(
        _FakeUpload(payload),
        tmp_path / "hooked.mp4",
        10**9,
        on_chunk=seen.extend,
    )

    assert bytes(seen) == payload


@pytest.mark.asyncio
async def test_an_oversized_upload_is_refused_and_leaves_nothing_behind(tmp_path):
    upload = _FakeUpload(b"y" * (CHUNK_SIZE * 5))
    destination = tmp_path / "toobig.mp4"

    with pytest.raises(UploadTooLargeError):
        await stream_upload_to_disk(upload, destination, CHUNK_SIZE * 2)

    assert not destination.exists()
    # The rest of the body is never pulled across once the limit is passed.
    assert upload.bytes_read <= CHUNK_SIZE * 3


@pytest.mark.asyncio
async def test_no_route_handler_reads_a_whole_upload_at_once():
    """An AST guard: a bare `.read()` in a route is an unbounded read into memory."""
    offenders = []
    for path in sorted(ROUTES_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "read"
                and not node.args
                and not node.keywords
            ):
                offenders.append(f"{path.name}:{node.lineno}")

    assert not offenders, f"whole-file reads on the event loop: {offenders}"


async def _project(db, project_id):
    db.add(Project(id=project_id, user_id="user-1", name=project_id))
    await db.commit()


@pytest.mark.asyncio
async def test_asset_uploads_record_the_size_they_streamed(user_client, db):
    await _project(db, "up-proj-1")
    payload = b"a" * 4096

    overlay = await user_client.post(
        "/api/projects/up-proj-1/overlays",
        data={"overlay_type": "intro", "duration": "2.0"},
        files={"file": ("intro.png", payload, "image/png")},
    )
    audio = await user_client.post(
        "/api/projects/up-proj-1/audio",
        files={"file": ("bed.mp3", payload, "audio/mpeg")},
    )
    watermark = await user_client.post(
        "/api/projects/up-proj-1/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("logo.png", payload, "image/png")},
    )

    assert overlay.json()["file_size_bytes"] == len(payload)
    assert audio.json()["file_size_bytes"] == len(payload)
    assert watermark.json()["file_size_bytes"] == len(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,form,filename",
    [
        ("/api/projects/up-proj-2/overlays", {"overlay_type": "intro"}, "intro.mp4"),
        ("/api/projects/up-proj-2/audio", None, "bed.mp3"),
        ("/api/projects/up-proj-2/watermark", {"position": "top-left"}, "logo.png"),
    ],
)
async def test_an_asset_upload_past_the_limit_is_refused(
    user_client, db, monkeypatch, url, form, filename
):
    """These three endpoints had no ceiling at all before they streamed."""
    await _project(db, "up-proj-2")
    monkeypatch.setattr(settings, "upload_max_size_mb", 1)

    res = await user_client.post(
        url,
        data=form or {},
        files={"file": (filename, b"z" * (2 * 1024 * 1024), "application/octet-stream")},
    )

    assert res.status_code == 413
    assert "1 MB" in res.json()["detail"]
