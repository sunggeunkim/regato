"""Clip-aggregate persistence — the one home for reading and mutating clips.

Functions flush; callers own the transaction boundary (``db.commit()``), matching
the convention in ``job_repository``. Scoped reads compose the tenant-scope seam.
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import tenant_scope
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, job_tags

_SORT_COLUMNS = {
    "date": ClipRecord.created_at,
    "virality": ClipRecord.virality_score,
    "duration": ClipRecord.duration,
}


async def get_clip(db: AsyncSession, clip_id: str) -> ClipRecord | None:
    """One clip with its exports and the job it belongs to.

    The job comes along because every caller needs it: a clip is only readable
    if its job is, and ``can_access_job`` asks the job who owns it. Handlers
    check access against ``clip.job`` rather than fetching the job again -
    ``job_repository.get_job`` would answer with the whole job graph, every
    other clip of that job included, to decide one clip's visibility.
    """
    result = await db.execute(
        select(ClipRecord)
        .options(selectinload(ClipRecord.exports), selectinload(ClipRecord.job))
        .where(ClipRecord.id == clip_id)
    )
    return result.scalar_one_or_none()


async def add_clip(db: AsyncSession, job_id: str, clip_data: dict) -> ClipRecord:
    exports_data = clip_data.pop("exports", [])
    clip = ClipRecord(job_id=job_id, **clip_data)
    db.add(clip)
    await db.flush()

    for exp in exports_data:
        db.add(ClipExportRecord(clip_id=clip.id, **exp))
    await db.flush()
    return clip


async def update_clip(db: AsyncSession, clip_id: str, **kwargs) -> None:
    result = await db.execute(select(ClipRecord).where(ClipRecord.id == clip_id))
    clip = result.scalar_one_or_none()
    if not clip:
        return
    for key, value in kwargs.items():
        setattr(clip, key, value)
    await db.flush()


async def clear_clips(db: AsyncSession, job_id: str) -> None:
    result = await db.execute(select(ClipRecord).where(ClipRecord.job_id == job_id))
    for clip in result.scalars().all():
        await db.delete(clip)
    await db.flush()


async def delete_clip(db: AsyncSession, clip: ClipRecord) -> None:
    """Delete a clip; its export rows cascade away."""
    await db.delete(clip)
    await db.flush()


async def upsert_clip_export(
    db: AsyncSession,
    clip: ClipRecord,
    *,
    platform: str,
    filename: str,
    file_size_bytes: int,
    download_url: str,
) -> ClipExportRecord:
    """Update the clip's export for ``platform`` in place, or add a new one.

    Operates on the clip's already-loaded ``exports`` collection. Caller commits.
    """
    for export in clip.exports:
        if export.platform == platform:
            export.filename = filename
            export.file_size_bytes = file_size_bytes
            export.download_url = download_url
            await db.flush()
            return export

    export = ClipExportRecord(
        clip_id=clip.id,
        platform=platform,
        filename=filename,
        file_size_bytes=file_size_bytes,
        download_url=download_url,
    )
    # Append to the loaded relationship (not a bare db.add): the exports collection
    # has delete-orphan cascade, so a child attached only by FK would be reaped.
    clip.exports.append(export)
    await db.flush()
    return export


async def search_clips(
    db: AsyncSession,
    *,
    user_id: str,
    active_tenant_id: str | None,
    search: str | None = None,
    project_id: str | None = None,
    tag_id: str | None = None,
    platform: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str = "date",
    sort_order: str = "desc",
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[ClipRecord], int]:
    """Library search: completed-job clips visible to the user, with filters.

    Visibility (own clips + tenant-shared) is delegated to the tenant-scope seam.
    Returns ``(clips, total)``; the caller shapes the response.
    """
    ownership_filter = tenant_scope.library_clips(user_id, active_tenant_id)

    query = (
        select(ClipRecord)
        .join(JobRecord)
        .options(
            selectinload(ClipRecord.exports),
            selectinload(ClipRecord.job).selectinload(JobRecord.project),
            selectinload(ClipRecord.job).selectinload(JobRecord.tags),
        )
        .where(ownership_filter)
        .where(JobRecord.status == "complete")
    )
    count_query = (
        select(func.count(ClipRecord.id))
        .join(JobRecord)
        .where(ownership_filter)
        .where(JobRecord.status == "complete")
    )

    if search:
        search_filter = ClipRecord.title.ilike(f"%{search}%") | ClipRecord.description.ilike(
            f"%{search}%"
        )
        query = query.where(search_filter)
        count_query = count_query.where(search_filter)

    if project_id:
        query = query.where(JobRecord.project_id == project_id)
        count_query = count_query.where(JobRecord.project_id == project_id)

    if tag_id:
        query = query.join(job_tags, JobRecord.id == job_tags.c.job_id).where(
            job_tags.c.tag_id == tag_id
        )
        count_query = count_query.join(job_tags, JobRecord.id == job_tags.c.job_id).where(
            job_tags.c.tag_id == tag_id
        )

    if platform:
        platform_clip_ids = select(ClipExportRecord.clip_id).where(
            ClipExportRecord.platform == platform
        )
        query = query.where(ClipRecord.id.in_(platform_clip_ids))
        count_query = count_query.where(ClipRecord.id.in_(platform_clip_ids))

    if date_from:
        try:
            dt = datetime.fromisoformat(date_from)
            query = query.where(ClipRecord.created_at >= dt)
            count_query = count_query.where(ClipRecord.created_at >= dt)
        except ValueError:
            pass
    if date_to:
        try:
            dt = datetime.fromisoformat(date_to)
            query = query.where(ClipRecord.created_at <= dt)
            count_query = count_query.where(ClipRecord.created_at <= dt)
        except ValueError:
            pass

    sort_column = _SORT_COLUMNS.get(sort_by, ClipRecord.created_at)
    query = query.order_by(sort_column.asc() if sort_order == "asc" else sort_column.desc())

    total = (await db.execute(count_query)).scalar() or 0
    query = query.offset((page - 1) * per_page).limit(per_page)
    clips = (await db.execute(query)).scalars().unique().all()
    return list(clips), total
