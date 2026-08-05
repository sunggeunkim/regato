"""What a transcript costs the server to hand over.

A transcript is the largest JSON this app keeps. An hour of speech is about
nine thousand words, each with a start, an end, a text and a confidence, and
that is roughly 700 KB of compact JSON.

``GET /api/jobs/{id}/transcript`` used to read that file, parse it into Python,
hand the result to FastAPI, which walked every dict and list of it
(``jsonable_encoder``) and encoded it again. All of it on the event loop: 121 ms
per request during which the process served no other request, answered no SSE
stream and could not emit the pipeline's own progress events. Measured over five
requests for an hour-long transcript, a coroutine scheduled every millisecond
got zero turns in 606 ms.

The bytes on disk already *are* the response, so the fix is to stop building the
document a second time: read the file off the loop and hand it back. 8 ms per
request, and the same coroutine got a turn every time it asked. These tests pin
that the response is the stored bytes verbatim, that the loop keeps running
underneath, and that every JSON file a route touches goes through the
``json_io`` seam rather than being read on the loop.
"""

import ast
import asyncio
import json
import random
import string
import threading
import time
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from app.config import settings
from app.db_models import ClipRecord, JobRecord
from app.models import Transcript
from app.services import json_io


def _transcript(minutes: int) -> dict:
    """A plausible transcript: 150 words a minute, twelve to a segment."""
    rng = random.Random(minutes)
    total = 150 * minutes
    segments, at, written = [], 0.0, 0
    while written < total:
        words = []
        for _ in range(12):
            if written >= total:
                break
            text = "".join(rng.choices(string.ascii_lowercase, k=rng.randint(2, 9)))
            words.append(
                {"start": round(at, 2), "end": round(at + 0.35, 2), "text": text, "probability": 0.93}
            )
            at += 0.42
            written += 1
        segments.append(
            {
                "start": words[0]["start"],
                "end": words[-1]["end"],
                "text": " ".join(w["text"] for w in words),
                "words": words,
            }
        )
    return {"segments": segments, "language": "en", "duration": at}


async def _seed_job(db, job_id: str, user_id: str = "user-1") -> None:
    db.add(
        JobRecord(
            id=job_id,
            user_id=user_id,
            source_type="upload",
            status="complete",
            title="A job",
        )
    )
    await db.commit()


def _write_transcript(job_id: str, data: dict) -> Path:
    path = settings.data_dir / "jobs" / job_id / "transcript.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":")))
    return path


class _Ticker:
    """A coroutine that counts how often the event loop lets it run."""

    def __init__(self):
        self.ticks = 0
        self._stop = False
        self._task = None

    async def __aenter__(self):
        async def tick():
            while not self._stop:
                self.ticks += 1
                await asyncio.sleep(0.001)

        self._task = asyncio.create_task(tick())
        await asyncio.sleep(0.05)  # let it settle before counting
        self.ticks = 0
        return self

    async def __aexit__(self, *exc):
        self._stop = True
        await self._task


@pytest.mark.asyncio
async def test_the_transcript_endpoint_answers_with_the_stored_bytes(db, user_client):
    """No parse, no re-encode: what is on disk is what goes down the wire.

    The stored file here is deliberately an indented one, the shape every
    transcript written before this change has, because that is the formatting a
    parse-and-re-encode cannot preserve. An endpoint that returns these exact
    bytes is one that never took the document apart.
    """
    await _seed_job(db, "tx-verbatim")
    data = _transcript(2)
    path = settings.data_dir / "jobs" / "tx-verbatim" / "transcript.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))

    response = await user_client.get("/api/jobs/tx-verbatim/transcript")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.content == path.read_bytes()
    assert response.json() == data


@pytest.mark.asyncio
async def test_a_stored_transcript_is_byte_identical_to_a_json_response_of_it(db):
    """The saved form is the served form, so serving it costs nothing extra.

    ``json.dumps`` defaults to ``", "`` / ``": "`` separators and pydantic's
    ``model_dump_json`` does not, so writing a document with the defaults would
    inflate every response by about a tenth for no reason at all.
    """
    data = _transcript(1)
    path = settings.data_dir / "jobs" / "tx-bytes" / "transcript.json"

    await json_io.write_json(path, data)

    assert path.read_bytes() == JSONResponse(data).body


@pytest.mark.asyncio
async def test_serving_a_transcript_leaves_the_event_loop_free(db, user_client):
    """The loop keeps running for most of the time the request takes.

    The measure is a rate, not a count: a coroutine that wants a turn every
    millisecond against the milliseconds the requests actually took. Serving an
    hour of speech the old way took 121 ms a request and gave that coroutine one
    turn each - the turn it got between requests, from the awaits on the access
    check - which is 0.008 turns per millisecond. Handing back the stored bytes
    it is around 0.5. The threshold below sits far from both.
    """
    await _seed_job(db, "tx-loop")
    _write_transcript("tx-loop", _transcript(60))

    async with _Ticker() as ticker:
        started = time.perf_counter()
        for _ in range(5):
            response = await user_client.get("/api/jobs/tx-loop/transcript")
            assert response.status_code == 200
        elapsed_ms = (time.perf_counter() - started) * 1000

    assert ticker.ticks >= 0.1 * elapsed_ms


@pytest.mark.asyncio
async def test_a_clips_words_still_come_out_of_the_job_transcript(db, user_client):
    """A clip's transcript is filtered out of the whole job's - the seam moved
    that parse to a worker thread and must not have changed the answer."""
    await _seed_job(db, "tx-clip")
    db.add(
        ClipRecord(
            id="tx-clip-1",
            job_id="tx-clip",
            index=0,
            title="Clip 1",
            start_time=10.0,
            end_time=40.0,
            duration=30.0,
            virality_score=7,
        )
    )
    await db.commit()
    data = _transcript(2)
    _write_transcript("tx-clip", data)

    response = await user_client.get("/api/clips/tx-clip-1/transcript")

    assert response.status_code == 200
    words = response.json()["words"]
    all_words = [w for seg in data["segments"] for w in seg["words"]]

    assert words  # the clip's own stretch of speech, not the whole transcript
    assert len(words) < len(all_words)
    assert all(w["end"] > 10.0 and w["start"] < 40.0 for w in words)
    assert [w["text"] for w in words] == [
        w["text"] for w in all_words if w["end"] > 10.0 and w["start"] < 40.0
    ]


@pytest.mark.asyncio
async def test_a_missing_transcript_is_still_a_404(db, user_client):
    await _seed_job(db, "tx-absent")

    response = await user_client.get("/api/jobs/tx-absent/transcript")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_editing_segments_rewrites_the_document_compactly(db, user_client):
    await _seed_job(db, "tx-patch")
    path = _write_transcript("tx-patch", _transcript(2))

    response = await user_client.patch(
        "/api/jobs/tx-patch/transcript",
        json={"segments": [{"start": 0.0, "end": 1.0, "text": "hello", "words": []}]},
    )

    assert response.status_code == 200
    written = json.loads(path.read_text())
    assert written["segments"] == [{"start": 0.0, "end": 1.0, "text": "hello", "words": []}]
    assert written["language"] == "en"  # the rest of the document survives
    assert b'": ' not in path.read_bytes()  # no indentation, no padded separators


@pytest.mark.asyncio
async def test_json_io_reads_and_writes_off_the_loop_thread():
    """The parse and the serialise happen on a worker thread, not the loop."""
    loop_thread = threading.get_ident()
    seen = {}

    class _Model:
        @classmethod
        def model_validate_json(cls, data):
            seen["read"] = threading.get_ident()
            return cls()

        def model_dump_json(self):
            seen["write"] = threading.get_ident()
            return '{"segments":[]}'

    path = settings.data_dir / "jobs" / "tx-thread" / "transcript.json"

    await json_io.write_model(path, _Model())
    await json_io.read_model(path, _Model)

    assert seen["write"] != loop_thread
    assert seen["read"] != loop_thread


@pytest.mark.asyncio
async def test_reading_an_absent_file_answers_none_rather_than_raising():
    missing = settings.data_dir / "jobs" / "no-such-job" / "transcript.json"

    assert await json_io.read_bytes(missing) is None
    assert await json_io.read_json(missing) is None
    assert await json_io.read_model(missing, Transcript) is None


def test_no_route_reads_or_writes_a_file_on_the_event_loop():
    """A route handler is a coroutine on the loop, and ``Path.read_text`` holds
    the thread it is on until the last byte is parsed. The files these handlers
    touch are this app's own JSON documents - transcripts above all - so they go
    through ``json_io``, which does the work on a worker thread.

    This is a static check because the cost is invisible in a test: the suite's
    transcripts are a handful of words, and the endpoint is correct either way.
    Only the size of a real one makes the difference show.
    """
    routes_dir = Path(__file__).resolve().parents[1] / "app" / "routes"
    forbidden = {"read_text", "write_text"}
    offenders = []

    for module in sorted(routes_dir.glob("*.py")):
        tree = ast.parse(module.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in forbidden
            ):
                offenders.append(f"{module.name}:{node.lineno} {node.func.attr}")

    assert offenders == [], (
        "these read or write a file straight from a request coroutine; "
        f"use app.services.json_io instead: {offenders}"
    )
