from dataclasses import dataclass

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, load_only, selectinload

from app import tenant_scope
from app.db_models import (
    ClipRecord,
    JobRecord,
    PipelineMetric,
    Project,
    PromptVersion,
    Tag,
    job_tags,
)


async def create_job(
    db: AsyncSession,
    job_id: str,
    user_id: str,
    source_type: str,
    project_id: str | None = None,
    source_url: str | None = None,
    source_filename: str | None = None,
    source_key: str | None = None,
    title: str | None = None,
    platforms: str = "instagram,youtube,tiktok",
    mode: str = "ai",
    prompt_version_id: str | None = None,
    manual_segments: str | None = None,
    user_prompt: str | None = None,
    caption_style: str | None = None,
    audio_config: str | None = None,
    overlay_config: str | None = None,
    story_config: str | None = None,
    title_prefix: str | None = None,
    force_transcribe: bool = False,
) -> JobRecord:
    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type=source_type,
        source_url=source_url,
        source_filename=source_filename,
        source_key=source_key,
        title=title,
        platforms=platforms,
        mode=mode,
        prompt_version_id=prompt_version_id,
        manual_segments=manual_segments,
        user_prompt=user_prompt,
        caption_style=caption_style,
        audio_config=audio_config,
        overlay_config=overlay_config,
        story_config=story_config,
        title_prefix=title_prefix,
        force_transcribe=force_transcribe,
    )
    db.add(job)
    await db.flush()
    return job


async def get_job(db: AsyncSession, job_id: str) -> JobRecord | None:
    result = await db.execute(
        select(JobRecord)
        .options(
            selectinload(JobRecord.clips).selectinload(ClipRecord.exports),
            selectinload(JobRecord.tags),
            selectinload(JobRecord.project),
            selectinload(JobRecord.prompt_version),
            selectinload(JobRecord.user),  # Load creator info
        )
        .where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


# The columns an access decision reads, and nothing else. ``can_read_job`` asks
# two questions of a job - who owns it, and which project it belongs to - so a
# handler that fetches a job only to answer "may this person have this file?"
# needs no more than these. Loading the whole job for that question means the
# job's scene data (hundreds of kilobytes on a long video) and five more
# queries pulling every clip, every export, the tags, the project, the prompt
# version and the creator, all discarded before the response is written.
_ACCESS_COLUMNS = (JobRecord.id, JobRecord.user_id, JobRecord.project_id)


async def get_job_access(db: AsyncSession, job_id: str) -> JobRecord | None:
    """Load a job as an *access row*: the columns the access decision reads.

    Everything else on the record is left in the database, and no relationship
    is loaded. That makes this the right fetch for a handler whose only use of
    the job is ``can_access_job`` - a file download, a thumbnail, an SSE
    subscription - and the wrong one for anything that reads the job itself:
    touching a column that is not here costs a second query, and in an async
    session it raises rather than silently issuing one.
    """
    result = await db.execute(
        select(JobRecord).options(load_only(*_ACCESS_COLUMNS)).where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


# The columns the scene picker's own endpoint reads: the three an access
# decision needs, plus the scene data it is there to serve. Nothing else - a
# list of scenes has no use for the job's clips, their exports, its tags, its
# project, its prompt version or its creator, and fetching the whole graph for
# it cost five extra queries and every finished clip's metadata.
_SCENE_COLUMNS = (*_ACCESS_COLUMNS, JobRecord.scene_data)


async def get_job_scenes(db: AsyncSession, job_id: str) -> JobRecord | None:
    """Load a job as a *scene row*: the access columns plus ``scene_data``.

    An access row with one more column on it, for the one handler that wants
    the scene data itself. The same rule holds: reading anything else off the
    result costs a second query, and in an async session it raises.
    """
    result = await db.execute(
        select(JobRecord).options(load_only(*_SCENE_COLUMNS)).where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


# The columns the two endpoints that stop or restart a job read: the three an
# access decision needs, what the job is doing now, and where its video came
# from. Both of those endpoints then throw the job's clips away, so fetching
# the clips, their exports and the job's scenes to decide is reading rows in
# order to drop them.
_STATUS_COLUMNS = (
    *_ACCESS_COLUMNS,
    JobRecord.status,
    JobRecord.source_type,
    JobRecord.source_url,
)


async def get_job_status(db: AsyncSession, job_id: str) -> JobRecord | None:
    """Load a job as a *status row*: the access columns, plus what it is doing
    and where its video came from.

    An access row with a few more columns on it, the same shape as a scene row
    and for the same reason: a handler wants the decision *and* a couple of the
    job's own columns, and the whole graph to get them is five extra queries
    and every scene of a scene-mode job. The same rule holds - reading anything
    else off the result costs a second query, and in an async session it
    raises.

    Deleting a job and retrying one both take this. Neither is about the job's
    contents: one removes them and the other renders them again.
    """
    result = await db.execute(
        select(JobRecord).options(load_only(*_STATUS_COLUMNS)).where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


# The columns the prompt panel reads. A job's own page asks for this the
# moment it opens - the panel that shows which prompt produced these clips and
# lets somebody edit it - so it runs beside ``GET /api/jobs/{id}`` on every
# view of an AI, scene or story job. What it wants is the prompt version and
# five of its columns; what fetching the whole graph for it costs is the clips,
# every export of every clip, the tags, the project, the creator and the job's
# own ``scene_data``, all read a second time in the same page load.
_PROMPT_VERSION_COLUMNS = (
    PromptVersion.id,
    PromptVersion.version,
    PromptVersion.system_prompt,
    PromptVersion.user_prompt,
    PromptVersion.min_clip_duration,
    PromptVersion.max_clip_duration,
)


async def get_job_prompt(db: AsyncSession, job_id: str) -> JobRecord | None:
    """Load a job as a *prompt row*: the access columns, plus its prompt version.

    An access row with one relationship on it, joined rather than fetched
    separately and only for the columns the panel prints, so this is one
    statement rather than six. The prompt version is left to an outer join
    because most jobs have none - a job launched without a project, or in
    manual mode, simply carries no version and the panel falls back to the
    defaults.

    The same rule as every other partial row holds: reading anything else off
    the job costs a second query, and in an async session it raises.
    """
    result = await db.execute(
        select(JobRecord)
        .options(
            load_only(*_ACCESS_COLUMNS),
            joinedload(JobRecord.prompt_version).load_only(*_PROMPT_VERSION_COLUMNS),
        )
        .where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


async def get_job_config(db: AsyncSession, job_id: str) -> JobRecord | None:
    """Load a job as a *config row*: its own columns, and its project's tenant.

    This is what a pipeline run reads before it starts: the platforms to export
    to, the mode, the prompt, the caption/audio/overlay/story settings, and the
    tenant anything filed on the job's behalf may be visible to - which is its
    project's. Every one of those is a column of the job itself, so unlike the
    access, scene and caption rows this one keeps all of them; what it drops is
    the *graph*. ``get_job`` pulls the clips, every export of every clip, the
    tags, the prompt version and the creator in five further queries, and a run
    started by retry finds all of those already there and reads none of them.

    The project is joined rather than fetched separately, and only for the one
    column asked of it, so this is one statement rather than six.
    """
    result = await db.execute(
        select(JobRecord)
        .options(joinedload(JobRecord.project).load_only(Project.tenant_id))
        .where(JobRecord.id == job_id)
    )
    return result.scalar_one_or_none()


async def set_title_if_empty(db: AsyncSession, job_id: str, title: str) -> None:
    """Give a job a title, unless it already has one.

    The download stage auto-fills a job's title from the video it fetched, and
    only when the person who launched it did not type one. Asking the database
    to make that check - rather than fetching the job, reading ``title`` in
    Python and writing back - is one statement instead of a read and a write,
    and the read it replaces was ``get_job``: the whole graph, six queries, to
    look at one column.
    """
    await db.execute(
        update(JobRecord)
        .where(
            JobRecord.id == job_id,
            (JobRecord.title.is_(None)) | (JobRecord.title == ""),
        )
        .values(title=title)
        .execution_options(synchronize_session="evaluate")
    )


@dataclass(frozen=True)
class JobListing:
    """One row of a job list: the job, and how many clips it has.

    The count comes as a number rather than as the clips themselves because a
    list of jobs only ever shows how many there are. Loading the clips - and
    every export of every clip - to call ``len`` on them is the whole page's
    worth of finished-video metadata fetched and serialised so that one card
    can print "8 clips".
    """

    job: JobRecord
    clip_count: int


# The columns a job listing reads. Everything else on the row is left in the
# database: a job's scene data, its stage timings, its manual segments and its
# caption/audio/overlay/story settings are all JSON blobs that no list shows,
# and scene data in particular runs to hundreds of kilobytes on a long video -
# twenty of those is the bulk of a dashboard's payload, fetched and thrown away.
# Reading a deferred column later needs a second query, so nothing but
# ``JobSummaryOut`` may be built from these rows.
_LISTING_COLUMNS = (
    JobRecord.id,
    JobRecord.user_id,
    JobRecord.project_id,
    JobRecord.status,
    JobRecord.source_type,
    JobRecord.source_url,
    JobRecord.source_filename,
    JobRecord.title,
    JobRecord.platforms,
    JobRecord.mode,
    JobRecord.user_prompt,
    JobRecord.progress_percent,
    JobRecord.progress_message,
    JobRecord.error,
    JobRecord.title_prefix,
    JobRecord.shared_with_tenant,
    JobRecord.started_at,
    JobRecord.finished_at,
    JobRecord.created_at,
)


async def list_user_jobs(
    db: AsyncSession,
    user_id: str,
    project_id: str | None = None,
    tag_id: str | None = None,
    status: str | None = None,
    page: int = 1,
    per_page: int = 20,
    active_tenant_id: str | None = None,
) -> tuple[list[JobListing], int]:
    eager = [
        load_only(*_LISTING_COLUMNS),
        selectinload(JobRecord.tags),
        selectinload(JobRecord.project),
        selectinload(JobRecord.user),  # Load creator info
    ]

    clip_count = (
        select(func.count(ClipRecord.id))
        .where(ClipRecord.job_id == JobRecord.id)
        .correlate(JobRecord)
        .scalar_subquery()
    )

    # Scope jobs to the active tenant context via the shared tenant-scope seam
    base_filter = tenant_scope.visible_jobs(user_id, active_tenant_id)

    query = select(JobRecord, clip_count).options(*eager).where(base_filter)
    count_query = select(func.count(JobRecord.id)).where(base_filter)

    if project_id:
        query = query.where(JobRecord.project_id == project_id)
        count_query = count_query.where(JobRecord.project_id == project_id)
    if status:
        query = query.where(JobRecord.status == status)
        count_query = count_query.where(JobRecord.status == status)
    if tag_id:
        query = query.join(job_tags).where(job_tags.c.tag_id == tag_id)
        count_query = count_query.join(job_tags).where(job_tags.c.tag_id == tag_id)

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    query = query.order_by(JobRecord.created_at.desc())
    query = query.offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(query)
    listings = [JobListing(job=job, clip_count=count or 0) for job, count in result.all()]
    return listings, total


async def update_job(db: AsyncSession, job_id: str, **kwargs) -> None:
    """Write some columns of one job, without reading the job first.

    This is the most-called write in the app by a wide margin: every progress
    message, every status transition and every stage timing of every pipeline
    run goes through it, which is well over a hundred calls on a single job.
    Fetching the row to mutate it in Python cost a second round trip and read
    every column of it - including ``scene_data``, which on a scene-mode job is
    tens to hundreds of kilobytes - to set a percentage integer. So a job that
    detected 400 scenes then re-read those scenes on every later progress
    message, some megabytes in all, and none of it was ever looked at.

    ``synchronize_session="evaluate"`` keeps a job already loaded in this
    session in step with the write, in Python and without a query of its own.
    That is what makes this safe for the request handlers, which fetch a job,
    update it and then serialise it: the criteria is always a primary key and
    the values are always plain literals, so the evaluation cannot fail into
    the "fetch" strategy and quietly reinstate the second statement.
    """
    if not kwargs:
        return
    await db.execute(
        update(JobRecord)
        .where(JobRecord.id == job_id)
        .values(**kwargs)
        .execution_options(synchronize_session="evaluate")
    )


async def delete_job(db: AsyncSession, job_id: str) -> None:
    """Remove a job, everything filed under it and every link to it.

    Four statements, whatever the job holds: its clips and their exports (the
    two ``clip_repository.clear_clips`` issues), the rows tying it to its tags,
    and the job's own row. Handing the job object to the session instead makes
    the job's whole graph the price of removing it - the clips and exports have
    to be fetched before the flush can delete them one row at a time, and the
    fetch that produced the object carried the job's ``scene_data`` as well,
    which on a detected hour of video is hundreds of kilobytes read out to be
    dropped. Measured on a 20-clip, 80-export, 400-scene job on real
    PostgreSQL 16, fetch and delete together: 9 statements and 16.5 ms against
    5 and 5.2 ms.

    The tag links are removed here rather than left to the database, because
    they are the one thing referencing a job whose removal this app has always
    done itself - and SQLite, which the test suite runs on, enforces no foreign
    key unless it is asked to.
    """
    from app.clip_repository import clear_clips

    await clear_clips(db, job_id)
    await db.execute(
        delete(job_tags)
        .where(job_tags.c.job_id == job_id)
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        delete(JobRecord)
        .where(JobRecord.id == job_id)
        .execution_options(synchronize_session=False)
    )
    await db.flush()


async def add_tag_to_job(db: AsyncSession, job_id: str, tag_id: str) -> None:
    # The job is wanted for its tag collection alone, so none of its own
    # columns are read - and one of them is ``scene_data``, which on a detected
    # hour of video runs to hundreds of kilobytes. The route has already
    # decided access off an access row; this is the write.
    result = await db.execute(
        select(JobRecord)
        .options(load_only(JobRecord.id), selectinload(JobRecord.tags))
        .where(JobRecord.id == job_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        return

    tag_result = await db.execute(select(Tag).where(Tag.id == tag_id))
    tag = tag_result.scalar_one_or_none()
    if not tag:
        return

    if tag not in job.tags:
        job.tags.append(tag)
        await db.flush()


async def remove_tag_from_job(db: AsyncSession, job_id: str, tag_id: str) -> None:
    # Same as ``add_tag_to_job``: the tags are the point, the job's own columns
    # are not.
    result = await db.execute(
        select(JobRecord)
        .options(load_only(JobRecord.id), selectinload(JobRecord.tags))
        .where(JobRecord.id == job_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        return

    tag_result = await db.execute(select(Tag).where(Tag.id == tag_id))
    tag = tag_result.scalar_one_or_none()
    if tag and tag in job.tags:
        job.tags.remove(tag)
        await db.flush()


async def add_pipeline_metric(db: AsyncSession, job_id: str, stage: str, started_at, finished_at=None, duration_seconds=None) -> PipelineMetric:
    metric = PipelineMetric(
        job_id=job_id,
        stage=stage,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=duration_seconds,
    )
    db.add(metric)
    await db.flush()
    return metric
