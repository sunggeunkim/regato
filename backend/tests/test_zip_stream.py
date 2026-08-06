"""The batch-download archive is produced as a stream, not as an object in memory.

The property that matters is the one a unit test can actually see: however much
material goes into the archive, only a chunk of it is held at once, and the
first bytes are available before the last file has been read. Everything else
here guards the archive itself staying readable while that is true - a zip
written front to back records each entry's size and CRC after its data instead
of seeking back to patch the header, and getting that wrong produces a file that
looks fine until something tries to open it.
"""

import asyncio
import io
import tracemalloc
import zipfile

import pytest

from app.services import zip_stream


def _write(path, payload: bytes):
    path.write_bytes(payload)
    return path


async def _collect(entries) -> bytes:
    chunks = []
    async for chunk in zip_stream.stream_zip(zip_stream.as_entries(entries)):
        chunks.append(chunk)
    return b"".join(chunks)


@pytest.mark.asyncio
async def test_archive_round_trips(tmp_path):
    one = _write(tmp_path / "one.bin", b"first payload" * 500)
    two = _write(tmp_path / "two.bin", b"second payload" * 700)

    archive = zipfile.ZipFile(
        io.BytesIO(await _collect([(one, "a/one.mp4"), (two, "a/two.mp4")]))
    )

    assert archive.testzip() is None
    assert archive.namelist() == ["a/one.mp4", "a/two.mp4"]
    assert archive.read("a/one.mp4") == one.read_bytes()
    assert archive.read("a/two.mp4") == two.read_bytes()


@pytest.mark.asyncio
async def test_entry_sizes_and_crcs_are_recorded(tmp_path):
    """A stream cannot seek back to fix the header, so this is the failure mode."""
    payload = b"x" * (zip_stream.CHUNK_SIZE + 12345)
    source = _write(tmp_path / "big.bin", payload)

    archive = zipfile.ZipFile(io.BytesIO(await _collect([(source, "big.mp4")])))
    info = archive.getinfo("big.mp4")

    assert info.file_size == len(payload)
    assert info.compress_size == len(payload)
    assert info.CRC == zipfile.crc32(payload) & 0xFFFFFFFF
    assert archive.read("big.mp4") == payload


@pytest.mark.asyncio
async def test_entries_keep_their_modification_time(tmp_path):
    """Named by string instead, every extracted clip would be dated 1980-01-01."""
    source = _write(tmp_path / "dated.bin", b"payload")

    archive = zipfile.ZipFile(io.BytesIO(await _collect([(source, "dated.mp4")])))

    assert archive.getinfo("dated.mp4").date_time[0] > 1980


@pytest.mark.asyncio
async def test_only_a_chunk_of_the_archive_is_ever_in_memory(tmp_path):
    """Twenty chunks of material, and the peak stays near one chunk."""
    blob = b"m" * zip_stream.CHUNK_SIZE
    sources = []
    for i in range(4):
        path = tmp_path / f"clip_{i}.bin"
        with open(path, "wb") as handle:
            for _ in range(5):
                handle.write(blob)
        sources.append((path, f"clip_{i}.mp4"))

    total = 0
    tracemalloc.start()
    async for chunk in zip_stream.stream_zip(zip_stream.as_entries(sources)):
        total += len(chunk)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert total > 20 * zip_stream.CHUNK_SIZE
    # Two chunks of headroom: the one being read and the one being yielded.
    assert peak < 3 * zip_stream.CHUNK_SIZE


@pytest.mark.asyncio
async def test_files_are_read_only_as_the_client_takes_them(tmp_path):
    """The second file is untouched while the first is still going out."""
    opened = []

    async def entries():
        for i in range(3):
            path = tmp_path / f"lazy_{i}.bin"
            path.write_bytes(b"z" * (zip_stream.CHUNK_SIZE * 2))
            opened.append(path.name)
            yield path, f"lazy_{i}.mp4"

    stream = zip_stream.stream_zip(entries())
    await stream.__anext__()

    assert opened == ["lazy_0.bin"]

    async for _ in stream:
        pass

    assert opened == ["lazy_0.bin", "lazy_1.bin", "lazy_2.bin"]


@pytest.mark.asyncio
async def test_the_loop_keeps_running_while_the_archive_is_written(tmp_path):
    """Reading a file and folding it in are both blocking; they belong off the loop."""
    source = _write(tmp_path / "chunky.bin", b"q" * (zip_stream.CHUNK_SIZE * 8))

    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0)
            ticks += 1

    ticker = asyncio.create_task(tick())
    await _collect([(source, "chunky.mp4")])
    ticker.cancel()

    assert ticks > 0


@pytest.mark.asyncio
async def test_an_empty_archive_is_still_a_valid_zip(tmp_path):
    archive = zipfile.ZipFile(io.BytesIO(await _collect([])))

    assert archive.namelist() == []
