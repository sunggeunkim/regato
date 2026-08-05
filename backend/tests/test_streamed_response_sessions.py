"""A response that streams must not hold the database connection it was decided on.

A handler that answers with a stream has not finished when it returns: the body
is produced afterwards, chunk by chunk. FastAPI closes a ``yield`` dependency
only once the last chunk has gone, so without care the session ``get_db`` opened
- and the pooled connection its first query checked out, inside an open
transaction - is held for the whole of it.

The worst of that is the progress channel, which lives as long as the run it
reports on. Measured against PostgreSQL 16, twenty job pages open on running
jobs held all twenty of the pool's connections, every one *idle in transaction*;
a further page view's twenty concurrent requests then took 368 ms and opened
nine fresh PostgreSQL connections, against 126 ms and none once the streams own
nothing.

Two things are pinned here. The behavioural half drives the app as raw ASGI and
looks at the session at the moment the response starts, which is after the
handler has returned and before the dependency is torn down - the only window in
which the question can be asked. The static half walks every route module,
because the failure mode is silent: a handler that forgets costs nothing
visible until the pool runs dry under load.
"""

import ast
import asyncio
from pathlib import Path

import pytest

from app.config import settings
from app.database import get_db
from app.db_models import ClipExportRecord, ClipRecord, JobRecord
from app.event_bus import event_bus
from app.main import app

ROUTES_DIR = Path(__file__).resolve().parents[1] / "app" / "routes"

#: Calling any of these is what makes a handler's response outlive it.
_STREAMING_CALLS = {
    "StreamingResponse",
    "EventSourceResponse",
    "file_response",
    "stream_in_thread",
}
_RELEASE = "release_session"


@pytest.fixture
def request_sessions():
    """Every session ``get_db`` hands to a request, kept for inspection.

    The suite's own override is restored afterwards so nothing leaks into the
    next test.
    """
    from tests.conftest import TestSessionLocal, override_get_db

    captured = []

    async def recording_get_db():
        async with TestSessionLocal() as session:
            captured.append(session)
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = recording_get_db
    try:
        yield captured
    finally:
        app.dependency_overrides[get_db] = override_get_db


async def _asgi_get(path, cookies, *, on_response_start=None, on_body=None):
    """Drive the app directly, so the response can be watched as it is produced.

    httpx's ASGI transport joins every body message before handing anything
    back, so nothing that goes through it can see the window this test is about.
    """
    cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"cookie", cookie.encode())],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    }

    sent = []
    finished = asyncio.Event()
    delivered = False

    async def receive():
        # One request body, then nothing until the response is done: a streaming
        # response watches this channel for a disconnect, so answering in a
        # tight loop would spin forever.
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.start" and on_response_start:
            on_response_start(message)
        if message["type"] == "http.response.body":
            if on_body:
                on_body(message)
            if not message.get("more_body"):
                finished.set()

    await app(scope, receive, send)
    return sent


async def _seed_job_with_a_clip(db, job_id="stream-job", user_id="user-1"):
    job = JobRecord(
        id=job_id, user_id=user_id, source_type="youtube",
        status="complete", title="Test Video",
    )
    db.add(job)
    await db.flush()
    clip = ClipRecord(
        id=f"clip-{job_id}", job_id=job_id, index=0, title="Clip",
        start_time=0.0, end_time=10.0, duration=10.0, virality_score=8,
    )
    db.add(clip)
    await db.flush()
    db.add(ClipExportRecord(
        id=f"export-{job_id}", clip_id=clip.id, platform="instagram",
        filename="clip_000_instagram.mp4", file_size_bytes=13,
        download_url=f"/api/clips/{job_id}/clip_000_instagram.mp4",
    ))
    await db.commit()

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_000_instagram.mp4").write_bytes(b"fake-mp4-data")
    return job_id


def _held(sessions):
    """Which of the request's sessions still hold a connection.

    A session that has run a query has autobegun a transaction and checked a
    connection out of the pool; it gives it back when the transaction ends.
    ``in_transaction()`` is therefore the readable form of "this request is
    still holding one of the pool's twenty".
    """
    return [s for s in sessions if s.in_transaction()]


@pytest.mark.asyncio
async def test_progress_stream_holds_no_connection_while_it_runs(
    approved_user, user_client, db, request_sessions
):
    """The channel that lives as long as the run holds nothing for its length."""
    job_id = await _seed_job_with_a_clip(db, job_id="sse-job")

    held_at_start = []

    async def drive():
        return await _asgi_get(
            f"/api/jobs/{job_id}/events",
            dict(user_client.cookies),
            on_response_start=lambda _: held_at_start.append(_held(request_sessions)),
        )

    task = asyncio.create_task(drive())
    # Let the handler run and the response begin before anything is published.
    for _ in range(50):
        await asyncio.sleep(0.01)
        if held_at_start:
            break

    assert held_at_start, "the response never started"
    assert held_at_start[0] == [], (
        "the progress stream is holding a pooled connection for the length of the run"
    )

    event_bus.publish(job_id, "complete", {"ok": True})
    sent = await asyncio.wait_for(task, timeout=5)

    # And it still says what it was opened to say.
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert b"complete" in body


@pytest.mark.asyncio
async def test_clip_file_holds_no_connection_while_its_bytes_go_out(
    approved_user, user_client, db, request_sessions
):
    """The busiest response here, and the one paced by whoever is reading it."""
    job_id = await _seed_job_with_a_clip(db, job_id="file-job")

    held_at_start = []
    sent = await _asgi_get(
        f"/api/clips/{job_id}/clip_000_instagram.mp4",
        dict(user_client.cookies),
        on_response_start=lambda _: held_at_start.append(_held(request_sessions)),
    )

    assert sent[0]["status"] == 200
    assert held_at_start[0] == []
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert body == b"fake-mp4-data"


@pytest.mark.asyncio
async def test_export_bundle_holds_no_connection_while_the_archive_streams(
    approved_user, user_client, db, request_sessions
):
    """A gigabyte of exports goes out at the client's pace, owning nothing."""
    job_id = await _seed_job_with_a_clip(db, job_id="zip-job")

    held = []
    sent = await _asgi_get(
        f"/api/jobs/{job_id}/download",
        dict(user_client.cookies),
        on_response_start=lambda _: held.append(_held(request_sessions)),
        on_body=lambda _: held.append(_held(request_sessions)),
    )

    assert sent[0]["status"] == 200
    assert held and all(h == [] for h in held)


@pytest.mark.asyncio
async def test_scene_thumbnail_holds_no_connection(
    approved_user, user_client, db, request_sessions
):
    """One request per cell of the picker's grid, and a detected hour has hundreds."""
    job_id = await _seed_job_with_a_clip(db, job_id="thumb-job")
    scenes_dir = settings.data_dir / "jobs" / job_id / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    (scenes_dir / "scene_000.jpg").write_bytes(b"fake-jpeg")

    held_at_start = []
    sent = await _asgi_get(
        f"/api/jobs/{job_id}/scenes/0/thumbnail",
        dict(user_client.cookies),
        on_response_start=lambda _: held_at_start.append(_held(request_sessions)),
    )

    assert sent[0]["status"] == 200
    assert held_at_start[0] == []


# --- the static half ------------------------------------------------------


def _route_handlers():
    """Every ``@router....``-decorated function in the route modules, by file."""
    for path in sorted(ROUTES_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            decorated = any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and isinstance(d.func.value, ast.Name)
                and d.func.value.id == "router"
                for d in node.decorator_list
            )
            if decorated:
                yield path.name, node


def _called_names(node):
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            func = sub.func
            if isinstance(func, ast.Name):
                names.add(func.id)
            elif isinstance(func, ast.Attribute):
                names.add(func.attr)
    return names


def _streaming_handlers():
    for filename, node in _route_handlers():
        called = _called_names(node)
        if called & _STREAMING_CALLS:
            yield filename, node, called


def test_every_streaming_handler_releases_its_session():
    """A handler whose answer outlives it gives the connection back first.

    Static rather than behavioural because the failure is silent: a handler that
    forgets serves exactly the same bytes, and the only evidence is a pool that
    runs dry when enough people have a page open.
    """
    offenders = [
        f"{filename}:{node.name}"
        for filename, node, called in _streaming_handlers()
        if _RELEASE not in called
    ]
    assert offenders == [], (
        "these handlers stream a response while still holding the request's "
        f"database connection: {offenders}"
    )


def test_the_guard_covers_every_streaming_route():
    """Not vacuous: the walk really finds the handlers it is about."""
    found = {node.name for _, node, _ in _streaming_handlers()}
    for expected in (
        "job_events",
        "download_clip",
        "batch_download_clips",
        "get_scene_thumbnail",
        "get_source_video",
        "get_clip_poster",
        "download_clip_subtitle",
        "preview_audio",
        "preview_overlay",
        "preview_watermark",
    ):
        assert expected in found, f"{expected} is not seen as a streaming handler"


def test_the_guard_reports_a_handler_that_forgets():
    """And it fails when one does - checked against a handler written to forget."""
    source = (
        "@router.get('/x')\n"
        "async def leaky(db=Depends(get_db)):\n"
        "    return StreamingResponse(body())\n"
    )
    node = ast.parse(source).body[0]
    called = _called_names(node)
    assert called & _STREAMING_CALLS
    assert _RELEASE not in called
