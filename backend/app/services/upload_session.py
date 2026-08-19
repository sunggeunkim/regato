"""A video on its way to the server, before any job exists for it.

A source video cannot be sent in one request over the public site. Cloudflare
refuses a body over 100 MB at its own edge, three hops before anything we run,
and answers the browser itself - so the bytes never reach the origin and
nothing in our logs records that they were tried. The browser sends the file in
pieces instead, and this module is where they are put back together.

The shape of it:

- **begin** mints a session and declares how large the video will be, so one
  that could never be accepted is refused before a byte moves.
- **append** adds one chunk at a stated offset to a staged file.
- **claim** turns a finished session into a job's source video: hashed once,
  renamed into the job's directory, and the session removed.
- **discard** and **sweep** get rid of the ones nobody finishes.

Two things about the design are worth knowing before changing it.

*The staged file's own size is the received offset.* No column mirrors it, so
there is nothing to drift, and a process killed mid-chunk leaves a file whose
size is honestly whatever landed - which is exactly what a client resuming
needs to be told. It also means a gigabyte arrives with two database writes
rather than one per chunk.

*Claiming deletes the row.* "Already used" and "never existed" become one
answer, which is also the right one to give a client that has lost track.
"""

import asyncio
import errno
import logging
import os
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete as sql_delete
from sqlalchemy import select

from app.config import settings
from app.db_models import UploadSession
from app.services.source_cache import digest_file

logger = logging.getLogger(__name__)

#: How much of the file the browser sends per request.
#:
#: An order of magnitude under Cloudflare's 100 MB edge limit and well under
#: the ceiling nginx puts on the API, so a chunk never comes close to either.
#: Large enough that an 849 MB video is about a hundred requests rather than
#: thousands, small enough that a chunk lost to a dropped connection costs
#: seconds to send again.
#:
#: The client is told this number rather than knowing it, so changing it needs
#: no new frontend build. An offset is a byte position rather than a chunk
#: index, so a transfer begun under one value resumes cleanly under another.
CHUNK_SIZE = 8 * 1024 * 1024

#: How long an untouched transfer is kept before the sweep takes it. Resuming
#: is meant to survive a closed laptop, and a day of a stray gigabyte is cheap
#: next to silently binning somebody's upload.
ABANDONED_AFTER_SECONDS = 24 * 3600


class UploadRefused(Exception):
    """The upload cannot be accepted as asked - too large, or not finished."""


async def _release_row(db, session: UploadSession) -> None:
    """Give up this upload's row, or say it was never ours to give up.

    Always before its bytes are touched. A claim releases its per-upload lock
    before its transaction commits, so a give-up can hold that lock while a
    claim is still in the air; removing the file first would delete bytes a job
    about to be committed still needs, leaving a job with no source video and
    nothing to run. Taking the row first means the loser finds out before it
    has removed anything.

    The removal is a statement rather than `db.delete`, because only the
    statement reports how many rows it took. A stale ORM delete does not raise:
    it emits a warning - "expected to delete 1 row(s); 0 were matched" - and
    carries on, so a guard written around an exception here catches nothing and
    every caller quietly believes it holds the upload. `rowcount` is the
    database's own answer to "was it mine to take", and one winner is exactly
    what it says.
    """
    taken = await db.execute(
        sql_delete(UploadSession).where(UploadSession.id == session.id)
    )
    if taken.rowcount != 1:
        # Somebody else has this upload. Its bytes are no longer ours to remove.
        raise LookupError("upload not found or already used")
    # The row is gone; drop the stale object so nothing reads it as live. The
    # lock is not removed here - `_guard` does that when the last caller lets
    # go, which also covers the ones that never get this far.
    db.expunge(session)


class OffsetMismatch(Exception):
    """A chunk arrived somewhere other than where the file currently ends.

    Carries the true offset, because the client's next move is always to carry
    on from there, and making it ask again would cost a second round trip. It
    is also what makes a resend harmless: a client that never heard the answer
    to a chunk resends it, gets this, and sees it already landed.
    """

    def __init__(self, received: int) -> None:
        super().__init__(f"expected the next chunk at {received}")
        self.received = received


@dataclass(frozen=True)
class ClaimedUpload:
    """What a finished upload leaves for the job being created from it.

    `staged_path` is where the bytes still are. They stay there until the job
    that claimed them is durable - see `place_source`.
    """

    source_key: str
    filename: str | None
    staged_path: Path


def max_upload_bytes() -> int:
    """The largest video this deployment accepts, as bytes."""
    return settings.upload_max_size_mb * 1024 * 1024


def staged_path(upload_id: str) -> Path:
    """Where a session's bytes accumulate.

    Flat, one file per session, so the sweep is a single directory scan.
    `data/uploads` is created by `settings.ensure_dirs()` and nothing else
    writes there.
    """
    return settings.data_dir / "uploads" / f"{upload_id}.part"


async def received_offset(upload_id: str) -> int:
    """How much of a session has landed, read from the bytes themselves."""
    return await asyncio.to_thread(_size_on_disk, staged_path(upload_id))


def _size_on_disk(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        # Nothing sent yet, which is a legitimate offset rather than an error.
        return 0


async def begin_upload(
    db,
    *,
    user_id: str,
    project_id: str,
    filename: str | None,
    size_bytes: int,
) -> UploadSession:
    """Start a transfer, refusing up front one that could never be accepted."""
    if size_bytes <= 0:
        raise UploadRefused("A file must have some bytes in it")
    if size_bytes > max_upload_bytes():
        raise UploadRefused(f"File exceeds {settings.upload_max_size_mb} MB limit")

    session = UploadSession(
        user_id=user_id,
        project_id=project_id,
        filename=filename,
        size_bytes=size_bytes,
    )
    db.add(session)
    await db.flush()
    return session


async def append_chunk(db, session: UploadSession, *, offset: int, chunk: bytes) -> int:
    """Add one chunk to the end of a staged file, returning the new offset.

    The chunk must start exactly where the file currently ends. Anything else
    is refused rather than accommodated: writing past the end would leave a
    hole, and a file whose size claims bytes that never arrived would tell a
    resuming client to skip them.
    """
    if not chunk:
        # A chunk of nothing would pass every check below and answer 200 with
        # the offset unchanged, which a client reads as "carry on from where
        # you already were" - and it asks again, forever. Cheap to send by
        # accident too: any middlebox that strips a body produces exactly this.
        raise UploadRefused("A chunk must carry some bytes")

    async with _guard(session.id):
        path = staged_path(session.id)
        landed = await asyncio.to_thread(_size_on_disk, path)
        if offset != landed:
            raise OffsetMismatch(landed)

        ceiling = min(session.size_bytes, max_upload_bytes())
        if landed + len(chunk) > ceiling:
            # Past what this upload said it would be. Give up on it entirely
            # rather than truncating: a client that overran its own declared
            # size has lost the plot, and leaving a half file for it to resume
            # into is worse than making it start again.
            await _release_row(db, session)
            await _remove_staged(session.id)
            raise UploadRefused(f"File exceeds {settings.upload_max_size_mb} MB limit")

        await asyncio.to_thread(_write_at, path, offset, chunk)
        # The row is deliberately not touched here. Stamping `updated_at` per
        # chunk would be a database write - and a row lock a concurrent claim
        # or discard then waits on - about a hundred times for one video, to
        # record something the file already says: the sweep reads the staged
        # file's modification time, which every chunk moves for free.
        return landed + len(chunk)


def _write_at(path: Path, offset: int, chunk: bytes) -> None:
    """Blocking, and megabytes at a time, so it is only ever called in a thread.

    Position-addressed rather than appended, so two writers that somehow raced
    the same offset write the same bytes over each other instead of doubling
    the file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        written = 0
        while written < len(chunk):
            written += os.pwrite(fd, chunk[written:], offset + written)
    finally:
        os.close(fd)


async def claim_for_job(db, upload_id: str, *, user_id: str) -> ClaimedUpload:
    """Take a finished transfer for a job, without yet moving its bytes.

    Raises `LookupError` when there is no such session for this person, which
    covers one already claimed - the row is gone either way, and a client that
    lost track deserves the same answer as one asking about nothing.

    The bytes deliberately do *not* move here. This runs inside the request's
    transaction, and removing the row is only flushed, so anything that raises
    before the caller commits rolls it back and the upload is resumable again.
    A rename cannot be rolled back with it - the filesystem knows nothing about
    the transaction - so moving the file here would leave a restored session
    row insisting the transfer is resumable while its bytes sat somewhere else
    entirely, under a job that was never created and which nothing sweeps.
    The caller commits, then calls `place_source`.
    """
    async with _guard(upload_id):
        session = (
            await db.execute(
                select(UploadSession)
                .where(
                    UploadSession.id == upload_id,
                    UploadSession.user_id == user_id,
                )
                # Locked for the length of the transaction, not just of the
                # lock above. That one is released when this returns, while the
                # row's removal stays uncommitted until the caller commits - so
                # without this a second request reads the row as still there,
                # spends the hash on it, and only finds out when its own delete
                # matches nothing. Ignored by SQLite, which serialises writes
                # anyway.
                .with_for_update()
            )
        ).scalar_one_or_none()
        if session is None:
            raise LookupError("upload not found or already used")

        path = staged_path(upload_id)
        landed = await asyncio.to_thread(_size_on_disk, path)
        if landed != session.size_bytes:
            raise UploadRefused(
                f"Upload is not finished: {landed} of {session.size_bytes} bytes"
            )

        filename = session.filename
        # Hashed once, here, at the moment it becomes a job. A digest cannot be
        # carried between requests - it holds a live hashlib object - so this
        # is the first point the whole file exists to be read. Not per run and
        # not per retry, which is what ADR 0005 rules out.
        source_key = await asyncio.to_thread(digest_file, path)

        await _release_row(db, session)

        return ClaimedUpload(
            source_key=source_key, filename=filename, staged_path=path
        )


async def place_source(staged: Path, destination: Path) -> None:
    """Move a claimed upload's bytes to where the job expects to find them.

    Called *after* the job is committed, so the two states either side of this
    are both consistent: before it, the session row is intact and the bytes are
    still staged, so the transfer is resumable; after it, the job exists and
    its source is where the pipeline looks. The window between the commit and
    this is the one place a failure leaves a job with no source, and such a job
    is marked failed by `fail_stranded_jobs` at the next restart.
    """
    await asyncio.to_thread(_move_into_place, staged, destination)


def _move_into_place(part: Path, destination: Path) -> None:
    """Rename the staged file to the job's source video.

    A rename, not a copy: both live under `DATA_DIR`, so this is one filesystem
    and moving 849 MB costs nothing at all. The fallback exists only for a
    deployment that split them across mounts, where the rename cannot work; it
    is not a supported layout, so it says so in the log rather than passing
    silently.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(part, destination)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        logger.warning(
            "DATA_DIR/uploads and DATA_DIR/jobs are on different filesystems, "
            "so %s had to be copied to %s rather than renamed",
            part,
            destination,
        )
        shutil.copyfile(part, destination)
        os.unlink(part)


async def discard_upload(db, session: UploadSession) -> None:
    """Give up on a transfer and take its bytes with it."""
    async with _guard(session.id):
        await _release_row(db, session)
        await _remove_staged(session.id)


async def sweep_abandoned_uploads(db) -> int:
    """Collect transfers nobody came back to, and bytes nobody owns.

    Runs at startup beside `fail_stranded_jobs`, on the same reasoning: what is
    left over from before the process started is nobody's work in progress.
    Unlike a stranded job there is nothing to report to a user, so it is
    removed rather than marked.
    """
    cutoff = time.time() - ABANDONED_AFTER_SECONDS
    sessions = (await db.execute(select(UploadSession))).scalars().all()

    swept = 0
    live_ids = set()
    for session in sessions:
        path = staged_path(session.id)
        touched = await asyncio.to_thread(_last_touched, path, session)
        if touched > cutoff:
            live_ids.add(session.id)
            continue
        # Row then bytes, as everywhere else. Nothing races a startup sweep,
        # but a file that disagreed with the rule stated above would read as a
        # second opinion about it.
        await db.delete(session)
        await _remove_staged(session.id)
        swept += 1
    await db.flush()

    # Bytes with no session at all: a crash between writing the file and
    # committing the row. Nothing else would ever collect these.
    for orphan in await asyncio.to_thread(_staged_files):
        if orphan.stem in live_ids:
            continue
        if await asyncio.to_thread(_mtime, orphan) > cutoff:
            continue
        await asyncio.to_thread(_unlink, orphan)

    return swept


def _last_touched(path: Path, session: UploadSession) -> float:
    """When this transfer last moved, from the bytes if there are any.

    The file's own modification time is the honest answer, because a session
    whose chunks are still arriving is being written to whatever the row says.
    A session with no file yet falls back to when it was created.
    """
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        stamp = session.updated_at or session.created_at
        return stamp.timestamp() if stamp else 0.0


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return float("inf")


def _staged_files() -> list[Path]:
    staging = settings.data_dir / "uploads"
    if not staging.is_dir():
        return []
    return sorted(staging.glob("*.part"))


def _unlink(path: Path) -> None:
    path.unlink(missing_ok=True)


async def _remove_staged(upload_id: str) -> None:
    await asyncio.to_thread(_unlink, staged_path(upload_id))


def _now():
    return datetime.now(timezone.utc)


@dataclass
class _Guard:
    """A transfer's lock, and how many callers currently want it."""

    lock: asyncio.Lock
    wanted: int = 0


#: One lock per transfer, so two chunks of the same upload cannot interleave
#: between reading the offset and writing at it. Process-local, which holds
#: because this app runs a single worker; `os.pwrite` and the strict offset
#: check are what keep the file correct even if that ever stops being true.
#:
#: Kept only while somebody holds or is queued for it. Removing them on the
#: success path instead would leak: the id is supplied by the caller and its
#: lock is taken before the row is looked up, so every request naming an upload
#: that does not exist - an ordinary 400 that any account can send in a loop -
#: would leave one behind for the life of the process. So would an upload that
#: is begun, receives a chunk, and is then abandoned to the sweep.
_locks: dict[str, _Guard] = {}


@asynccontextmanager
async def _guard(upload_id: str):
    """Hold this transfer's lock, and forget it once nobody wants it."""
    entry = _locks.get(upload_id)
    if entry is None:
        entry = _locks[upload_id] = _Guard(lock=asyncio.Lock())
    entry.wanted += 1
    try:
        async with entry.lock:
            yield
    finally:
        entry.wanted -= 1
        # The last one out takes it with them, however they are leaving -
        # returned, refused, or raised.
        if entry.wanted == 0:
            _locks.pop(upload_id, None)
