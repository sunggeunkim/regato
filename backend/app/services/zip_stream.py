"""Handing a zip archive to the client as it is built, a chunk at a time.

A batch download is a zip of every export of every clip in a job, and those are
videos: a twenty-clip job exported to four platforms is eighty files and can run
to well over a gigabyte. Building that zip into a ``BytesIO`` puts the whole
archive in the process's memory before the client receives a single byte, so the
server pays the peak twice over - once in resident memory, once in the wait
before the download appears to start - and two people downloading at the same
time pay it twice again.

Nothing about a zip requires that. The archive is written front to back, so each
piece can go out as soon as it exists. :func:`stream_zip` writes into a sink that
keeps only what has not yet been yielded, so memory stays at one chunk however
large the archive is, and the client starts receiving immediately.

The entries are stored, not deflated: the contents are already-compressed H.264,
where deflate spends CPU to make the file slightly bigger. That also means the
archive is roughly the sum of its files, which is why its size is worth caring
about.

Reading a file and folding it into the archive both block - the read on disk, the
CRC on the CPU - so each chunk is handled in a worker thread, for the same reason
every storage transfer is (see :mod:`app.services.storage`).
"""

import asyncio
import zipfile
from pathlib import Path
from typing import AsyncIterator, BinaryIO, Iterable, Tuple

# Bytes moved from the source file into the archive per step. Big enough that a
# 50 MB export is ~50 hops rather than thousands, small enough that this is the
# whole of the archive held in memory at any moment.
CHUNK_SIZE = 1024 * 1024

ZipEntry = Tuple[Path, str]


class _ChunkSink:
    """A write-only file object that hands each write back to the caller.

    ``zipfile`` only needs ``write`` and ``flush`` from its output. Deliberately
    offering neither ``seek`` nor ``tell`` is what makes this work: ZipFile
    detects an unseekable output and records each entry's size and CRC in a data
    descriptor *after* the entry's bytes instead of seeking back to patch the
    header, which is exactly the front-to-back write a stream needs.
    """

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, data) -> int:
        chunk = bytes(data)
        self._chunks.append(chunk)
        return len(chunk)

    def flush(self) -> None:
        return None

    def drain(self) -> bytes:
        """Take everything written since the last drain."""
        buffered = b"".join(self._chunks)
        self._chunks.clear()
        return buffered


def _pump(src: BinaryIO, dest, sink: _ChunkSink) -> tuple[bytes, bool]:
    """Move one chunk from the source file into the archive.

    Returns the archive bytes that became available and whether the source has
    more to give. Runs in a worker thread: the read blocks on disk and the CRC
    the write computes is real CPU work, and a batch download is many files of
    many chunks.
    """
    chunk = src.read(CHUNK_SIZE)
    if not chunk:
        return b"", False
    dest.write(chunk)
    return sink.drain(), True


async def stream_zip(entries: AsyncIterator[ZipEntry]) -> AsyncIterator[bytes]:
    """Yield a zip archive of ``entries`` as it is written.

    ``entries`` yields ``(path, name_in_archive)`` pairs and is consumed lazily,
    so a caller that has to fetch each file from the object store first can do
    that one file ahead of the client rather than all of them up front.
    """
    sink = _ChunkSink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as archive:
        async for path, archive_name in entries:
            # from_file carries the file's own modification time into the
            # archive. Naming the entry by string instead would date every
            # extracted clip 1980-01-01, which is what zipfile falls back to.
            info = await asyncio.to_thread(
                zipfile.ZipInfo.from_file, path, archive_name
            )
            with archive.open(info, "w") as dest:
                header = sink.drain()
                if header:
                    yield header
                with open(path, "rb") as src:
                    while True:
                        payload, more = await asyncio.to_thread(_pump, src, dest, sink)
                        if payload:
                            yield payload
                        if not more:
                            break
            trailer = sink.drain()
            if trailer:
                yield trailer
    # The central directory, written when the archive closes.
    directory = sink.drain()
    if directory:
        yield directory


async def as_entries(entries: Iterable[ZipEntry]) -> AsyncIterator[ZipEntry]:
    """Adapt a plain sequence of entries for :func:`stream_zip`."""
    for entry in entries:
        yield entry
