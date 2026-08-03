"""The stored-transcript cache itself: identity, round trip, degradation.

Nothing here runs Whisper - a transcript is just a value, and this module is
about what happens to it once it exists. The pipeline's side of the bargain
(when a transcript is looked up and when one is filed) is in
test_transcript_reuse.py.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from app.db_models import TranscriptRecord
from app.models import Transcript, TranscriptSegment, Word
from app import transcript_repository
from app.services import transcript_cache
from app.services.storage import FakeStorageBackend, LocalStorageBackend
from tests.conftest import TestSessionLocal

YOUTUBE_KEY = "youtube:dQw4w9WgXcQ"
UPLOAD_KEY = "sha256:" + "ab" * 32


def _transcript(text: str = "Hello world", duration: float = 2.0) -> Transcript:
    words = [
        Word(start=0.0, end=1.0, text=text.split()[0]),
        Word(start=1.0, end=2.0, text=text.split()[-1]),
    ]
    seg = TranscriptSegment(start=0.0, end=2.0, text=text, words=words)
    return Transcript(duration=duration, segments=[seg], language="en")


def _identity(source_key=YOUTUBE_KEY, model_size="large-v3-turbo",
              user_id="alice", tenant_id=None):
    identity = transcript_cache.identity_for(
        source_key, model_size=model_size, user_id=user_id, tenant_id=tenant_id
    )
    assert identity is not None
    return identity


async def _store(transcript, identity, tmp_path, storage=None):
    await transcript_cache.store(
        transcript,
        identity,
        session_maker=TestSessionLocal,
        storage=storage or LocalStorageBackend(),
        data_dir=tmp_path,
        device="cuda",
        compute_type="int8",
    )


async def _fetch(identity, tmp_path, storage=None):
    return await transcript_cache.fetch(
        identity,
        session_maker=TestSessionLocal,
        storage=storage or LocalStorageBackend(),
        data_dir=tmp_path,
    )


async def _rows(db):
    result = await db.execute(select(TranscriptRecord))
    return list(result.scalars().all())


# ---- identity ----

def test_a_job_whose_video_we_cannot_name_has_no_identity():
    """The stored value for "unknown video" is None, and it means this job
    takes part in nothing keyed on the video."""
    assert transcript_cache.identity_for(
        None, model_size="m", user_id="alice", tenant_id=None
    ) is None


def test_a_key_of_an_unrecognised_shape_has_no_identity_either(caplog):
    with caplog.at_level("WARNING"):
        identity = transcript_cache.identity_for(
            "vimeo:12345", model_size="m", user_id="alice", tenant_id=None
        )
    assert identity is None
    assert any("vimeo:12345" in r.getMessage() for r in caplog.records)


def test_identity_carries_where_an_entry_would_be_filed():
    assert _identity(YOUTUBE_KEY, tenant_id="t1").scope == "global"
    assert _identity(UPLOAD_KEY, tenant_id="t1").scope == "tenant:t1"
    assert _identity(UPLOAD_KEY, tenant_id=None).scope == "user:alice"


# ---- round trip ----

@pytest.mark.asyncio
async def test_a_stored_transcript_comes_back_intact(db, tmp_path):
    identity = _identity()
    await _store(_transcript("Hello world"), identity, tmp_path)

    back = await _fetch(identity, tmp_path)

    assert back is not None
    assert back.segments[0].text == "Hello world"
    assert back.language == "en"
    assert back.duration == 2.0
    assert [w.text for w in back.segments[0].words] == ["Hello", "world"]


@pytest.mark.asyncio
async def test_the_row_records_what_the_transcript_is_and_what_produced_it(db, tmp_path):
    await _store(_transcript(), _identity(), tmp_path)

    entry, = await _rows(db)
    assert entry.source_key == YOUTUBE_KEY
    assert entry.model_size == "large-v3-turbo"
    assert entry.scope == "global"
    assert entry.storage_key.endswith("large-v3-turbo.json")
    assert entry.segment_count == 1
    assert entry.duration == 2.0
    assert entry.language == "en"
    assert (entry.device, entry.compute_type) == ("cuda", "int8")


@pytest.mark.asyncio
async def test_the_canonical_bytes_are_a_real_file_under_the_data_directory(db, tmp_path):
    """Local mode has a no-op storage backend, so an entry that lived only in
    the object store would be unreadable there - which is most deployments."""
    await _store(_transcript(), _identity(), tmp_path)

    entry, = await _rows(db)
    assert (tmp_path / entry.storage_key).exists()


@pytest.mark.asyncio
async def test_a_remote_backend_pulls_the_transcript_back_when_it_is_not_local(
    db, tmp_path
):
    storage = FakeStorageBackend()
    identity = _identity()
    await _store(_transcript(), identity, tmp_path, storage=storage)

    entry, = await _rows(db)
    (tmp_path / entry.storage_key).unlink()

    assert await _fetch(identity, tmp_path, storage=storage) is not None


@pytest.mark.asyncio
async def test_a_zero_segment_transcript_is_stored_like_any_other(db, tmp_path):
    """A silent or music-only video is a legitimate, expensive-to-produce
    result. Refusing to store it means paying the full GPU cost for it every
    time, forever."""
    silent = Transcript(duration=90.0, segments=[], language="en")
    identity = _identity()
    await _store(silent, identity, tmp_path)

    entry, = await _rows(db)
    assert entry.segment_count == 0

    back = await _fetch(identity, tmp_path)
    assert back is not None and back.segments == []


# ---- misses ----

@pytest.mark.asyncio
async def test_nothing_stored_is_a_miss(db, tmp_path):
    assert await _fetch(_identity(), tmp_path) is None


@pytest.mark.asyncio
async def test_a_different_model_is_a_miss(db, tmp_path):
    """Changing WHISPER_MODEL_SIZE has to invalidate every entry, and this is
    how: old rows go cold and new ones are written beside them."""
    await _store(_transcript(), _identity(model_size="large-v3-turbo"), tmp_path)

    assert await _fetch(_identity(model_size="small"), tmp_path) is None


@pytest.mark.asyncio
async def test_another_tenants_upload_entry_is_a_miss(db, tmp_path):
    await _store(_transcript(), _identity(UPLOAD_KEY, tenant_id="t1"), tmp_path)

    assert await _fetch(_identity(UPLOAD_KEY, tenant_id="t2"), tmp_path) is None
    assert await _fetch(
        _identity(UPLOAD_KEY, user_id="bob", tenant_id=None), tmp_path
    ) is None


@pytest.mark.asyncio
async def test_a_youtube_entry_is_a_hit_from_any_tenant(db, tmp_path):
    await _store(_transcript(), _identity(YOUTUBE_KEY, tenant_id="t1"), tmp_path)

    from_elsewhere = await _fetch(
        _identity(YOUTUBE_KEY, user_id="bob", tenant_id="t2"), tmp_path
    )
    assert from_elsewhere is not None


# ---- broken entries ----

@pytest.mark.asyncio
async def test_a_missing_object_deletes_the_row_and_reads_as_a_miss(
    db, tmp_path, caplog
):
    identity = _identity()
    await _store(_transcript(), identity, tmp_path)
    entry, = await _rows(db)
    (tmp_path / entry.storage_key).unlink()

    with caplog.at_level("WARNING"):
        assert await _fetch(identity, tmp_path) is None

    assert await _rows(db) == []
    assert any("missing or unreadable" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_an_unparseable_object_deletes_the_row_and_reads_as_a_miss(
    db, tmp_path, caplog
):
    identity = _identity()
    await _store(_transcript(), identity, tmp_path)
    entry, = await _rows(db)
    (tmp_path / entry.storage_key).write_text("this is not a transcript")

    with caplog.at_level("WARNING"):
        assert await _fetch(identity, tmp_path) is None

    assert await _rows(db) == []


@pytest.mark.asyncio
async def test_a_model_name_that_cannot_be_a_path_disables_the_cache_quietly(
    db, tmp_path, caplog
):
    """A cache is an optimisation. Something it cannot express is a reason to
    stop caching, never a reason to fail a job."""
    identity = _identity(model_size="/models/whisper-local")

    with caplog.at_level("WARNING"):
        await _store(_transcript(), identity, tmp_path)
        assert await _fetch(identity, tmp_path) is None

    assert await _rows(db) == []
    assert any("the job is unaffected" in r.getMessage() for r in caplog.records)


# ---- last_used_at ----

@pytest.mark.asyncio
async def test_reuse_is_recorded_on_the_entry(db, tmp_path):
    """Nothing evicts anything today. This is so that when retention does come
    up it can be decided from what was reused rather than from a guess."""
    identity = _identity()
    await _store(_transcript(), identity, tmp_path)

    async with TestSessionLocal() as session:
        entry = (await session.execute(select(TranscriptRecord))).scalar_one()
        entry.last_used_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        await session.commit()

    assert await _fetch(identity, tmp_path) is not None

    async with TestSessionLocal() as session:
        entry = (await session.execute(select(TranscriptRecord))).scalar_one()
        assert entry.last_used_at.year > 2020


@pytest.mark.asyncio
async def test_a_failure_to_record_reuse_does_not_cost_a_transcription(
    db, tmp_path, monkeypatch, caplog
):
    """last_used_at is bookkeeping nobody reads yet. Losing a transcript we
    already have in hand over it would send a job to the GPU for nothing."""
    identity = _identity()
    await _store(_transcript("Hello world"), identity, tmp_path)

    async def _explode(*args, **kwargs):
        raise RuntimeError("the database blinked")

    monkeypatch.setattr(transcript_cache.transcript_repository, "touch_entry", _explode)

    with caplog.at_level("WARNING"):
        back = await _fetch(identity, tmp_path)

    assert back is not None and back.segments[0].text == "Hello world"
    assert any("record the reuse" in r.getMessage() for r in caplog.records)


# ---- concurrency ----

@pytest.mark.asyncio
async def test_two_runs_filing_the_same_video_resolve_to_one_entry(db, tmp_path, caplog):
    """Two jobs transcribing one video at once is wasteful, not wrong. The
    unique constraint is the only thing that can tell them apart, and the loser
    has to accept the winner's row rather than raise.

    This runs on SQLite like the rest of the suite, which is why the conflict
    is caught rather than expressed as a Postgres ON CONFLICT clause.
    """
    identity = _identity()

    await _store(_transcript("first pass"), identity, tmp_path)
    with caplog.at_level("INFO"):
        await _store(_transcript("second pass"), identity, tmp_path)

    count = (await db.execute(select(func.count(TranscriptRecord.id)))).scalar_one()
    assert count == 1
    assert await _fetch(identity, tmp_path) is not None
    # The conflict was hit and absorbed - not sidestepped by a lookup that
    # happened to find the row first, which would leave this path untested.
    assert any("keeping theirs" in r.getMessage() for r in caplog.records)
