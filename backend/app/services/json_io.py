"""Reading and writing this app's JSON files without stopping the server.

A transcript is the largest thing here that is JSON rather than video. An hour
of speech is about nine thousand words, each carrying a start, an end, a text
and a confidence, and that lands at roughly 700 KB of compact JSON. Reading one
is a megabyte off disk and eleven milliseconds of parsing; writing one is
fifteen milliseconds of serialising. Done straight from a coroutine that is the
event loop, so for that whole time the process serves no request, answers no
SSE stream and cannot emit the pipeline's own progress events - the same rule
``storage.upload_in_thread`` exists for, applied to the files that never leave
the machine.

The work goes to ``asyncio.to_thread``'s pool rather than to
``worker.run_in_thread``: that pool has four slots and belongs to ffmpeg and
Whisper, and a JSON parse parked in one of them would stall an unrelated job's
encoding.

Each function is one thread hop, parse and all, so a caller never pays two.
``read_*`` answer ``None`` for a file that is not there, because on every path
here a missing transcript is an ordinary answer rather than an error.

These files are read by programs and by nobody else, so they are written
compactly. Indenting a transcript costs 72% more bytes on disk, in the object
store and on the wire, and four times as long to serialise (65.6 ms against
14.7 ms on an hour of speech).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Protocol, TypeVar


class _JsonModel(Protocol):
    """The part of a pydantic model this module uses."""

    @classmethod
    def model_validate_json(cls, data: str | bytes) -> Any: ...

    def model_dump_json(self) -> str: ...


M = TypeVar("M", bound=_JsonModel)


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


async def read_bytes(path: Path) -> bytes | None:
    """The raw contents of a JSON file, or ``None`` if it is not there.

    For handing a stored document straight to a client: the bytes on disk are
    already the response body, so parsing them into Python and re-encoding them
    is work that cancels itself out.
    """
    return await asyncio.to_thread(_read_bytes, path)


def _read_json(path: Path) -> Any | None:
    raw = _read_bytes(path)
    return None if raw is None else json.loads(raw)


async def read_json(path: Path) -> Any | None:
    """A JSON file parsed into Python, or ``None`` if it is not there."""
    return await asyncio.to_thread(_read_json, path)


def _read_model(path: Path, model: type[M]) -> M | None:
    raw = _read_bytes(path)
    return None if raw is None else model.model_validate_json(raw)


async def read_model(path: Path, model: type[M]) -> M | None:
    """A JSON file parsed into a pydantic model, or ``None`` if it is not there.

    Raises whatever the model raises for contents it will not accept; a caller
    that treats an unparsable file as absent catches that itself, because the
    two are not the same thing everywhere.
    """
    return await asyncio.to_thread(_read_model, path, model)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


async def write_json(path: Path, data: Any) -> None:
    """Serialise ``data`` and write it, creating the parent directory.

    The separators are the tight ones rather than ``json.dumps``' default
    ``", "`` / ``": "``, so a document written here is byte-for-byte what a
    JSON response of the same data would be - which matters for the transcript,
    whose stored bytes are handed to the browser unchanged.
    """
    await asyncio.to_thread(
        lambda: _write_text(path, json.dumps(data, separators=(",", ":")))
    )


async def write_model(path: Path, model: _JsonModel) -> None:
    """Serialise a pydantic model and write it, creating the parent directory."""
    await asyncio.to_thread(lambda: _write_text(path, model.model_dump_json()))


async def copy_text(src: Path, dst: Path) -> None:
    """Duplicate a JSON file's contents without reading them into the loop."""
    await asyncio.to_thread(lambda: _write_text(dst, src.read_text()))
