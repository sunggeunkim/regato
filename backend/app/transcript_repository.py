"""Persistence for stored transcripts - the index of "we have already
transcribed this video with this model".

Follows the repository convention used elsewhere: every function flushes and
none of them commit, so the caller keeps the transaction boundary. That matters
more than usual here, because the caller is also the one that has to decide what
to do when two runs race to write the same entry.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import tenant_scope
from app.db_models import TranscriptRecord


async def find_entry(
    db: AsyncSession,
    *,
    source_key: str,
    model_size: str,
    user_id: str,
    tenant_id: str | None,
) -> TranscriptRecord | None:
    """The stored transcript this requester may reuse for this video, if any.

    Visibility comes from the tenant-scope seam rather than from a scope value
    the caller worked out itself, so "which entries may I see" is answered in
    the one place that answers it for jobs, clips and projects.

    At most one entry can match in practice - a video's entries are written
    under exactly one scope, decided by what kind of video it is - so the limit
    is a guard against a hand-written row rather than a real choice between
    candidates. Any match is a transcript of the same video by the same model,
    so taking the first is correct whichever it is.
    """
    result = await db.execute(
        select(TranscriptRecord)
        .where(
            TranscriptRecord.source_key == source_key,
            TranscriptRecord.model_size == model_size,
            tenant_scope.visible_transcripts(user_id, tenant_id),
        )
        .limit(1)
    )
    return result.scalars().first()


async def find_scoped_entry(
    db: AsyncSession,
    *,
    source_key: str,
    model_size: str,
    scope: str,
) -> TranscriptRecord | None:
    """The one entry a run of this job would write, if it is already there.

    Asked by a run that has been told to replace what is stored, so it looks up
    the row it is about to write over by the whole key rather than by what the
    requester may see. The scope it passes is the scope its own entry would be
    filed under, which is how a forced run corrects its own tenant's entry and
    can never reach into another one's.
    """
    result = await db.execute(
        select(TranscriptRecord).where(
            TranscriptRecord.source_key == source_key,
            TranscriptRecord.model_size == model_size,
            TranscriptRecord.scope == scope,
        )
    )
    return result.scalar_one_or_none()


async def get_entry(db: AsyncSession, entry_id: str) -> TranscriptRecord | None:
    """One entry by id, for a caller that already decided it may see it."""
    result = await db.execute(
        select(TranscriptRecord).where(TranscriptRecord.id == entry_id)
    )
    return result.scalar_one_or_none()


async def record_entry(
    db: AsyncSession,
    *,
    source_key: str,
    model_size: str,
    scope: str,
    storage_key: str,
    segment_count: int,
    duration: float,
    language: str,
    device: str,
    compute_type: str,
) -> TranscriptRecord:
    """Index a transcript that has already been written to storage.

    Raises on a conflicting entry rather than absorbing it. The unique
    constraint is the only thing that can tell two racing runs apart, and the
    caller is the one holding the transaction that has to be unwound before the
    winning row can be read.
    """
    entry = TranscriptRecord(
        source_key=source_key,
        model_size=model_size,
        scope=scope,
        storage_key=storage_key,
        segment_count=segment_count,
        duration=duration,
        language=language,
        device=device,
        compute_type=compute_type,
    )
    db.add(entry)
    await db.flush()
    return entry


async def replace_entry(
    db: AsyncSession,
    entry: TranscriptRecord,
    *,
    storage_key: str,
    segment_count: int,
    duration: float,
    language: str,
    device: str,
    compute_type: str,
) -> TranscriptRecord:
    """Point an existing entry at a transcript that has just replaced its own.

    Every field is rewritten, ``created_at`` included, because the row
    describes the transcript it points at and that transcript is a new one. The
    key - video, model and scope - is what stays, since it is what makes this
    the same entry rather than a second one beside it.
    """
    entry.storage_key = storage_key
    entry.segment_count = segment_count
    entry.duration = duration
    entry.language = language
    entry.device = device
    entry.compute_type = compute_type
    now = datetime.now(timezone.utc)
    entry.created_at = now
    # Never reused yet, exactly as for a freshly inserted entry.
    entry.last_used_at = now
    await db.flush()
    return entry


async def touch_entry(db: AsyncSession, entry: TranscriptRecord) -> None:
    """Record that this entry was reused just now.

    Nothing evicts anything today. This exists so that when the question of
    retention does come up it can be answered from what was actually reused
    rather than from a guess about what might be.
    """
    entry.last_used_at = datetime.now(timezone.utc)
    await db.flush()


async def drop_entry(db: AsyncSession, entry: TranscriptRecord) -> None:
    """Forget an entry whose stored transcript turned out to be unusable.

    The row is the claim that a transcript exists; when the object behind it is
    missing or unreadable the claim is false, and leaving it would send every
    later job down the same dead end.
    """
    await db.delete(entry)
    await db.flush()
