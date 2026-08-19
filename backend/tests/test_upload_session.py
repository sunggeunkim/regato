"""A video arriving in pieces, before any job exists for it.

Cloudflare refuses a request body over 100 MB at its own edge, so a source
video cannot be sent in one piece over the public site at all. It is staged
instead: a session is begun, chunks are appended to one file in order, and the
finished file is claimed into a job.

The invariant that matters most here is that a video split into pieces is still
the same video. A key built from chunks has to equal the key built from the
same bytes in one lump, or the transcript store would file one recording under
two identities.
"""

import hashlib
import os
import time

import pytest
from sqlalchemy import delete as sa_delete
from sqlalchemy import select

from app.config import settings
from app.db_models import Project, UploadSession
from app.services import upload_session
from app.services.upload_session import (
    OffsetMismatch,
    UploadRefused,
    append_chunk,
    begin_upload,
    claim_for_job,
    discard_upload,
    place_source,
    received_offset,
    staged_path,
    sweep_abandoned_uploads,
)


async def _project(db, name="Uploads"):
    project = Project(user_id="user-1", name=name)
    db.add(project)
    await db.flush()
    return project.id


async def _begin(db, project_id, *, size, filename="sermon.mp4", user_id="user-1"):
    session = await begin_upload(
        db,
        user_id=user_id,
        project_id=project_id,
        filename=filename,
        size_bytes=size,
    )
    await db.flush()
    return session


async def _send_all(db, session, payload, *, piece=7):
    """Append the whole payload the way a browser would, in order."""
    offset = 0
    while offset < len(payload):
        chunk = payload[offset : offset + piece]
        offset = await append_chunk(db, session, offset=offset, chunk=chunk)
    return offset


@pytest.mark.asyncio
async def test_a_video_sent_in_pieces_is_the_same_video(db, tmp_path):
    """The whole point: chunking must not change the identity of the bytes."""
    payload = bytes(range(256)) * 9_000
    session = await _begin(db, await _project(db), size=len(payload))

    await _send_all(db, session, payload, piece=4096)
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    claimed = await claim_for_job(db, session.id, user_id="user-1")
    await place_source(claimed.staged_path, job_dir / "source.mp4")

    assert claimed.source_key == f"sha256:{hashlib.sha256(payload).hexdigest()}"
    assert (job_dir / "source.mp4").read_bytes() == payload


@pytest.mark.asyncio
async def test_the_same_bytes_split_differently_are_one_video(db, tmp_path):
    """Two browsers, two chunk sizes, one recording. Nothing about how it was
    carried may reach the key."""
    payload = b"a sermon, in bytes" * 5_000
    keys = []

    for index, piece in enumerate((1024, 7919)):
        session = await _begin(db, await _project(db, f"p{index}"), size=len(payload))
        await _send_all(db, session, payload, piece=piece)
        keys.append((await claim_for_job(db, session.id, user_id="user-1")).source_key)

    assert keys[0] == keys[1]


@pytest.mark.asyncio
async def test_the_offset_is_the_staged_files_own_size(db):
    """Not a column. The bytes on disk are the only record of how far we got,
    so nothing can drift from them."""
    payload = b"x" * 5_000
    session = await _begin(db, await _project(db), size=len(payload))

    assert await received_offset(session.id) == 0
    await append_chunk(db, session, offset=0, chunk=payload[:2_000])

    assert await received_offset(session.id) == 2_000
    assert staged_path(session.id).stat().st_size == 2_000


@pytest.mark.asyncio
async def test_a_chunk_at_the_wrong_offset_is_refused_and_says_where_to_carry_on(db):
    """A refusal carries the true offset, so one round trip re-syncs a client
    that lost an answer rather than a guessing game."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"y" * 30)

    with pytest.raises(OffsetMismatch) as refusal:
        await append_chunk(db, session, offset=99, chunk=b"y" * 10)

    assert refusal.value.received == 30
    # And nothing was written: a rejected chunk must not move the offset.
    assert await received_offset(session.id) == 30


@pytest.mark.asyncio
async def test_a_chunk_sent_twice_does_not_land_twice(db):
    """The lost-answer case. The server appended, the reply never arrived, the
    client sends it again - the file must not grow by it twice."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"z" * 40)

    with pytest.raises(OffsetMismatch) as refusal:
        await append_chunk(db, session, offset=0, chunk=b"z" * 40)

    assert refusal.value.received == 40
    assert await received_offset(session.id) == 40


@pytest.mark.asyncio
async def test_bytes_beyond_the_declared_size_are_refused(db):
    session = await _begin(db, await _project(db), size=50)

    with pytest.raises(UploadRefused):
        await append_chunk(db, session, offset=0, chunk=b"q" * 51)

    assert await received_offset(session.id) == 0


@pytest.mark.asyncio
async def test_a_size_beyond_the_limit_is_refused_before_a_byte_is_sent(db, monkeypatch):
    """Refused up front, so nobody spends an hour uploading something that was
    never going to be accepted."""
    monkeypatch.setattr(settings, "upload_max_size_mb", 1)
    project_id = await _project(db)

    with pytest.raises(UploadRefused):
        await _begin(db, project_id, size=2 * 1024 * 1024)


@pytest.mark.asyncio
async def test_an_unfinished_upload_cannot_become_a_job(db, tmp_path):
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"w" * 60)

    with pytest.raises(UploadRefused):
        await claim_for_job(db, session.id, user_id="user-1")


@pytest.mark.asyncio
async def test_an_upload_can_only_become_one_job(db, tmp_path):
    """Claiming deletes the row, so the database picks the single winner."""
    payload = b"once" * 100
    session = await _begin(db, await _project(db), size=len(payload))
    await _send_all(db, session, payload, piece=len(payload))
    await claim_for_job(db, session.id, user_id="user-1")

    with pytest.raises(LookupError):
        await claim_for_job(db, session.id, user_id="user-1")


@pytest.mark.asyncio
async def test_claiming_leaves_nothing_staged_behind(db, tmp_path):
    payload = b"gone" * 50
    session = await _begin(db, await _project(db), size=len(payload))
    await _send_all(db, session, payload, piece=len(payload))
    part = staged_path(session.id)

    claimed = await claim_for_job(db, session.id, user_id="user-1")
    # Still staged: the bytes wait for the job to be durable before they move.
    assert part.exists()
    await place_source(claimed.staged_path, tmp_path / "source.mp4")

    assert not part.exists()
    assert (tmp_path / "source.mp4").read_bytes() == payload


@pytest.mark.asyncio
async def test_only_the_person_who_began_an_upload_may_use_it(db, tmp_path):
    payload = b"mine" * 50
    session = await _begin(db, await _project(db), size=len(payload))
    await _send_all(db, session, payload, piece=len(payload))

    with pytest.raises(LookupError):
        await claim_for_job(db, session.id, user_id="someone-else")


@pytest.mark.asyncio
async def test_giving_up_removes_the_staged_bytes(db):
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"bye" * 10)
    part = staged_path(session.id)

    await discard_upload(db, session)

    assert not part.exists()


@pytest.mark.asyncio
async def test_an_abandoned_upload_is_swept_with_its_bytes(db):
    """A day-old transfer nobody came back to. Not an error, just rubbish."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"old" * 10)
    await db.commit()
    part = staged_path(session.id)
    stale = time.time() - (25 * 3600)
    os.utime(part, (stale, stale))

    swept = await sweep_abandoned_uploads(db)

    assert swept == 1
    assert not part.exists()


@pytest.mark.asyncio
async def test_a_fresh_upload_survives_the_sweep(db):
    """Someone mid-transfer across a restart keeps their bytes."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"new" * 10)
    await db.commit()

    assert await sweep_abandoned_uploads(db) == 0
    assert staged_path(session.id).exists()


@pytest.mark.asyncio
async def test_staged_bytes_with_no_session_are_swept(db):
    """A crash between writing the file and committing the row leaves a file
    nothing owns, and nothing else would ever collect it."""
    orphan = settings.data_dir / "uploads" / "orphan-test-id.part"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"nobody's")
    stale = time.time() - (25 * 3600)
    os.utime(orphan, (stale, stale))

    await sweep_abandoned_uploads(db)

    assert not orphan.exists()


@pytest.mark.asyncio
async def test_appending_does_not_write_on_the_event_loop_thread(db, monkeypatch):
    """A chunk is megabytes and the writes are blocking, so they belong in a
    thread. The loop kept serving today's single-request upload badly enough
    that it wrote the whole file inline.

    Pinned by recording the thread the write runs on, not by timing: an
    earlier version counted event-loop ticks during the write and flaked in
    CI when a fast disk finished the whole 4 MB before the ticker's first
    1 ms sleep had elapsed - zero ticks with nothing wrong."""
    import threading

    session = await _begin(db, await _project(db), size=4 * 1024 * 1024)

    write_threads = []
    real_write_at = upload_session._write_at

    def recording_write_at(path, offset, chunk):
        write_threads.append(threading.get_ident())
        real_write_at(path, offset, chunk)

    monkeypatch.setattr(upload_session, "_write_at", recording_write_at)
    await append_chunk(db, session, offset=0, chunk=b"m" * (4 * 1024 * 1024))

    assert write_threads, "the write never happened"
    assert threading.get_ident() not in write_threads, (
        "the chunk was written on the event loop thread"
    )


def test_the_chunk_size_fits_through_the_proxy():
    """Cross-layer, and load-bearing precisely because it is invisible.

    A chunk travels over the public site, so it has to fit under two ceilings
    it cannot see: Cloudflare's 100 MB edge limit, which is the whole reason
    this feature exists, and the `client_max_body_size` nginx applies to the
    API. Raising CHUNK_SIZE past either would break uploading again, with a
    413 from a machine that keeps no log we can read.
    """
    assert upload_session.CHUNK_SIZE <= 32 * 1024 * 1024


@pytest.mark.asyncio
async def test_a_claim_that_loses_a_race_says_the_upload_is_gone(db):
    """Two requests for one upload: one wins, and the other must hear the
    ordinary answer rather than take bytes it does not own.

    The row is removed out of band here, exactly as the winning request's
    commit would remove it, leaving this caller holding an ORM object that
    still looks live. Nothing is stubbed: a stale delete is genuinely silent -
    SQLAlchemy warns "expected to delete 1 row(s); 0 were matched" and carries
    on - so the only thing that can catch this is asking the database how many
    rows the removal actually took.
    """
    payload = b"race" * 50
    session = await _begin(db, await _project(db), size=len(payload))
    await _send_all(db, session, payload, piece=len(payload))
    await db.commit()

    # Somebody else claims it.
    await db.execute(sa_delete(UploadSession).where(UploadSession.id == session.id))

    with pytest.raises(LookupError):
        await claim_for_job(db, session.id, user_id="user-1")


@pytest.mark.asyncio
async def test_giving_up_never_removes_bytes_it_could_not_release(db):
    """The ordering that keeps a claim in flight safe.

    A claim releases its per-upload lock before its transaction commits, so a
    discard can hold that lock while the claim is still in the air. If the file
    went first, the discard would delete bytes a job about to be committed
    still needs, leaving a job with no source video and nothing to run.
    """
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"keep" * 10)
    await db.commit()
    part = staged_path(session.id)

    await db.execute(sa_delete(UploadSession).where(UploadSession.id == session.id))

    with pytest.raises(LookupError):
        await discard_upload(db, session)

    assert part.exists(), "bytes of an upload somebody else claimed were deleted"


@pytest.mark.asyncio
async def test_an_overrun_never_removes_bytes_it_could_not_release(db):
    """Same ordering, same reason, on the path that gives up on an upload for
    sending more than it declared."""
    session = await _begin(db, await _project(db), size=50)
    await append_chunk(db, session, offset=0, chunk=b"a" * 10)
    await db.commit()
    part = staged_path(session.id)

    await db.execute(sa_delete(UploadSession).where(UploadSession.id == session.id))

    with pytest.raises(LookupError):
        await append_chunk(db, session, offset=10, chunk=b"b" * 100)

    assert part.exists()


@pytest.mark.asyncio
async def test_releasing_a_row_that_is_really_there_succeeds(db):
    """The other half, so the guard above cannot pass by refusing everything."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"ok" * 10)
    await db.commit()

    await discard_upload(db, session)

    assert not staged_path(session.id).exists()
    remaining = (
        await db.execute(select(UploadSession).where(UploadSession.id == session.id))
    ).scalar_one_or_none()
    assert remaining is None


@pytest.mark.asyncio
async def test_a_chunk_of_nothing_is_refused(db):
    """An empty chunk passes every other check and answers with the offset
    unchanged, which a client reads as "carry on from where you were" - so it
    asks again, and again. A body-stripping middlebox produces exactly this."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"x" * 10)

    with pytest.raises(UploadRefused):
        await append_chunk(db, session, offset=10, chunk=b"")

    assert await received_offset(session.id) == 10


@pytest.mark.asyncio
async def test_appending_does_not_write_the_row(db):
    """A gigabyte is about a hundred chunks, and the module, the model and the
    ADR all say that costs two database writes rather than a hundred. Stamping
    the row per chunk would also take a lock a concurrent claim waits on."""
    session = await _begin(db, await _project(db), size=100)
    await db.commit()
    before = session.updated_at

    await append_chunk(db, session, offset=0, chunk=b"y" * 10)

    assert session.updated_at == before


@pytest.mark.asyncio
async def test_a_transfer_leaves_no_lock_behind(db, tmp_path):
    """The per-upload locks are held in a module-level dict, so anything that
    adds one without removing it grows for the life of the process."""
    payload = b"tidy" * 50
    session = await _begin(db, await _project(db), size=len(payload))
    await _send_all(db, session, payload, piece=len(payload))
    claimed = await claim_for_job(db, session.id, user_id="user-1")
    await place_source(claimed.staged_path, tmp_path / "source.mp4")

    assert upload_session._locks == {}


@pytest.mark.asyncio
async def test_claiming_an_upload_that_never_existed_leaves_no_lock(db):
    """The id comes from the caller and its lock is taken before the row is
    looked up, so a request naming nothing - an ordinary refusal any account
    can send in a loop - must not leave one behind."""
    with pytest.raises(LookupError):
        await claim_for_job(db, "no-such-upload", user_id="user-1")

    assert upload_session._locks == {}


@pytest.mark.asyncio
async def test_an_abandoned_transfer_leaves_no_lock(db):
    """Begun, sent a chunk, then never claimed or discarded. The sweep takes
    the row and the bytes a day later but knows nothing about locks."""
    session = await _begin(db, await _project(db), size=100)
    await append_chunk(db, session, offset=0, chunk=b"z" * 10)

    assert upload_session._locks == {}
