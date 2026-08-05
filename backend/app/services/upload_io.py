"""Receiving an uploaded file onto disk without holding it in memory.

Everything a user uploads to this app is media - a source video, an intro card,
a music bed, a logo - and the largest of them is allowed to be two gigabytes.
``await file.read()`` answers with the whole of it as one ``bytes`` object, so
one request costs the process as much memory as the file is long, and two people
uploading at once cost it twice; the ``write_bytes`` that follows then stops the
event loop for as long as the disk takes, which means no other request served
and no progress event delivered while the bytes land.

``stream_upload_to_disk`` moves an upload a chunk at a time and does the writing
in a thread, so the process holds one chunk however large the upload is and the
loop keeps ticking throughout.  It is also the one home for the size limit: the
caller passes the bound, and a refused upload has its partial file removed before
``UploadTooLargeError`` leaves, so nothing is left on disk for a later step to
mistake for a complete file.

The thread pool is ``asyncio.to_thread``'s, not ``worker.run_in_thread``'s, for
the same reason ``storage.upload_in_thread`` chooses it: the worker pool has four
slots and they belong to ffmpeg and Whisper.
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

from starlette.datastructures import UploadFile

CHUNK_SIZE = 1024 * 1024


class UploadTooLargeError(Exception):
    """Raised when an upload runs past the byte limit its caller set."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"Upload exceeds {max_bytes} bytes")
        self.max_bytes = max_bytes


async def stream_upload_to_disk(
    file: UploadFile,
    destination: Path,
    max_bytes: int,
    on_chunk: Callable[[bytes], None] | None = None,
) -> int:
    """Write an upload to ``destination`` a chunk at a time; answer its size.

    ``on_chunk`` sees each chunk as it goes past, which is the one moment the
    whole file is in our hands - a caller that needs to hash the content gets it
    here rather than by reading gigabytes back off disk afterwards.  It runs on
    the event loop, so it must be cheap; hashing a megabyte is.

    Raises ``UploadTooLargeError`` as soon as the count passes ``max_bytes``,
    without reading the rest.
    """
    written = 0
    try:
        handle = await asyncio.to_thread(destination.open, "wb")
        try:
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise UploadTooLargeError(max_bytes)
                if on_chunk is not None:
                    on_chunk(chunk)
                await asyncio.to_thread(handle.write, chunk)
        finally:
            await asyncio.to_thread(handle.close)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return written
