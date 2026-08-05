"""Clip-aggregate persistence — the one home for reading and mutating clips.

Functions flush; callers own the transaction boundary (``db.commit()``), matching
the convention in ``job_repository``. Scoped reads compose the tenant-scope seam.
"""

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from app import tenant_scope
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, job_tags

_SORT_COLUMNS = {
    "date": ClipRecord.created_at,
    "virality": ClipRecord.virality_score,
    "duration": ClipRecord.duration,
}


# What a clip's own job is asked for, and therefore all it is loaded with.
#
# Three of these columns are the access decision (``tenant_scope.can_read_job``
# reads who owns the job and which project it is in). The other two are the
# only things a clip handler ever reads off its job: the platforms a re-export
# or a re-render should produce, and the job-wide caption style a clip falls
# back to when it has none of its own.
#
# Everything else stays in the database, and the one that matters is
# ``scene_data``: a scene-mode job's detected scenes run to hundreds of
# kilobytes, and every clip endpoint - opening an editor, cutting a poster,
# fetching a clip's words - used to read the whole array out to answer a
# yes/no question about the clip beside it. Reading any other column off one of
# these jobs raises, the same rule as a listing row, an access row and a
# caption row.
_CLIP_JOB_COLUMNS = (
    JobRecord.id,
    JobRecord.user_id,
    JobRecord.project_id,
    JobRecord.platforms,
    JobRecord.caption_style,
)


def _clip_eager_options():
    return (
        selectinload(ClipRecord.exports),
        selectinload(ClipRecord.job).load_only(*_CLIP_JOB_COLUMNS),
    )


async def get_clip(db: AsyncSession, clip_id: str) -> ClipRecord | None:
    """One clip with its exports and the job it belongs to.

    The job comes along because every caller needs it: a clip is only readable
    if its job is, and ``can_access_job`` asks the job who owns it. Handlers
    check access against ``clip.job`` rather than fetching the job again -
    ``job_repository.get_job`` would answer with the whole job graph, every
    other clip of that job included, to decide one clip's visibility.

    It comes along restricted to ``_CLIP_JOB_COLUMNS``, because a clip's job is
    wanted for the decision and for two settings, never for its scenes.
    """
    result = await db.execute(
        select(ClipRecord)
        .options(*_clip_eager_options())
        .where(ClipRecord.id == clip_id)
    )
    return result.scalar_one_or_none()


async def get_clips(db: AsyncSession, clip_ids: list[str]) -> dict[str, ClipRecord]:
    """The same clips ``get_clip`` answers with, for a whole batch at once.

    Keyed by id, and a missing id is simply absent - the caller decides what an
    unknown clip means. Three statements however long the list is: the clips,
    their exports, their jobs. Asking for them one at a time costs those three
    per clip, and the batch endpoints (delete a selection, merge a selection)
    are handed lists of twenty.
    """
    if not clip_ids:
        return {}
    result = await db.execute(
        select(ClipRecord)
        .options(*_clip_eager_options())
        .where(ClipRecord.id.in_(clip_ids))
    )
    return {clip.id: clip for clip in result.scalars().unique().all()}


async def add_clip(db: AsyncSession, job_id: str, clip_data: dict) -> ClipRecord:
    exports_data = clip_data.pop("exports", [])
    clip = ClipRecord(job_id=job_id, **clip_data)
    db.add(clip)
    await db.flush()

    for exp in exports_data:
        db.add(ClipExportRecord(clip_id=clip.id, **exp))
    await db.flush()
    return clip


async def max_clip_index(db: AsyncSession, job_id: str) -> int:
    """The highest ``index`` among a job's clips, or ``-1`` when it has none.

    Asked whenever a clip is added to a job that already has some. The obvious
    alternative - ``max(c.index for c in job.clips)`` - is one integer paid for
    with every clip of the job and every export of every clip, because that
    collection does not arrive on its own.
    """
    result = await db.execute(
        select(func.max(ClipRecord.index)).where(ClipRecord.job_id == job_id)
    )
    highest = result.scalar()
    return -1 if highest is None else highest


async def update_clip(db: AsyncSession, clip_id: str, **kwargs) -> None:
    result = await db.execute(select(ClipRecord).where(ClipRecord.id == clip_id))
    clip = result.scalar_one_or_none()
    if not clip:
        return
    for key, value in kwargs.items():
        setattr(clip, key, value)
    await db.flush()


async def clear_clips(db: AsyncSession, job_id: str) -> None:
    """Remove every clip of a job, and every export of those clips.

    Two statements, whatever the job holds. Asking the session to delete the
    clip *objects* costs a query per clip instead: the exports collection has
    ``delete-orphan`` on it, so the flush has to know which export rows belong
    to each clip before it can remove them, and a clip fetched on its own does
    not arrive with them - so it is a ``SELECT`` of one clip's exports, a
    ``DELETE`` of those and a ``DELETE`` of the clip, over and over. Measured
    on a 20-clip, 80-export job on real PostgreSQL 16: 61 statements and
    39.7 ms against 2 and 3.8 ms.

    The retry endpoint used to hide that by fetching the whole job graph first,
    which put the exports in the session at the price of five further queries
    and the job's own ``scene_data``. Measured over that endpoint's fetch and
    clear together: 9 statements and 15.3 ms against 3 and 4.5 ms.

    This is what a retry runs before it starts again, and what deleting a job
    runs on the way out.

    Nothing here reads the rows first, so the session is not synchronised
    against them either: both callers are done with this job's clips by the
    time they ask, and neither reads one afterwards. Leaving the sync on would
    put the query back - by criteria a `DELETE ... IN (SELECT ...)` cannot be
    evaluated in Python.
    """
    doomed_clips = select(ClipRecord.id).where(ClipRecord.job_id == job_id).scalar_subquery()
    await db.execute(
        delete(ClipExportRecord)
        .where(ClipExportRecord.clip_id.in_(doomed_clips))
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        delete(ClipRecord)
        .where(ClipRecord.job_id == job_id)
        .execution_options(synchronize_session=False)
    )
    await db.flush()


async def delete_clips(db: AsyncSession, clips: list[ClipRecord]) -> None:
    """Delete clips; their export rows cascade away.

    A batch is deleted in one flush rather than one per clip, which is what
    lets the session send a single statement per table instead of a round trip
    per row.
    """
    for clip in clips:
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

    A library card names the job a clip came from - its title, its project, its
    tags - and nothing else about it, so the job is loaded as a *caption row*:
    the three columns that answer that, and no more. The rest of a job record is
    the expensive part (a scene-mode job's ``scene_data`` runs to tens of
    kilobytes) and a page of twenty clips can name twenty different jobs.
    Reading any other column off one of these jobs raises rather than quietly
    issuing a second query, the same rule as a listing row in
    ``job_repository.list_user_jobs``.
    """
    ownership_filter = tenant_scope.library_clips(user_id, active_tenant_id)

    job_caption = selectinload(ClipRecord.job).load_only(
        JobRecord.id, JobRecord.title, JobRecord.project_id
    )
    query = (
        select(ClipRecord)
        .join(JobRecord)
        .options(
            selectinload(ClipRecord.exports),
            job_caption.selectinload(JobRecord.project),
            job_caption.selectinload(JobRecord.tags),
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
