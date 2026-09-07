from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app import tenant_scope
from app.analysis_model import to_record
from app.caption_language import to_record as caption_language_to_record
from app.db_models import ClipRecord, JobRecord, Tag, job_tags, PipelineMetric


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
    analysis_model: str | None = None,
    caption_language: str | None = None,
) -> JobRecord:
    # Settled here rather than by each route, so that a route added later can
    # neither leave the column empty nor file a model against a job that never
    # analyses. Empty has to keep meaning "made before the choice existed" and
    # nothing else; a second meaning would make the two indistinguishable.
    # See ADR 0009.
    analysis_model = to_record(mode, analysis_model)
    # Same rule for caption language: every new job writes a real code, so an
    # empty column keeps meaning "made before the choice existed". See ADR 0010.
    caption_language = caption_language_to_record(caption_language)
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
        analysis_model=analysis_model,
        caption_language=caption_language,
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


async def list_user_jobs(
    db: AsyncSession,
    user_id: str,
    project_id: str | None = None,
    tag_id: str | None = None,
    status: str | None = None,
    page: int = 1,
    per_page: int = 20,
    active_tenant_id: str | None = None,
) -> tuple[list[JobRecord], int]:
    eager = [
        selectinload(JobRecord.clips).selectinload(ClipRecord.exports),
        selectinload(JobRecord.tags),
        selectinload(JobRecord.project),
        selectinload(JobRecord.prompt_version),
        selectinload(JobRecord.user),  # Load creator info
    ]

    # Scope jobs to the active tenant context via the shared tenant-scope seam
    base_filter = tenant_scope.visible_jobs(user_id, active_tenant_id)

    query = select(JobRecord).options(*eager).where(base_filter)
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
    jobs = list(result.scalars().all())
    return jobs, total


async def update_job(db: AsyncSession, job_id: str, **kwargs) -> None:
    result = await db.execute(select(JobRecord).where(JobRecord.id == job_id))
    job = result.scalar_one_or_none()
    if not job:
        return
    for key, value in kwargs.items():
        setattr(job, key, value)
    await db.flush()


async def add_tag_to_job(db: AsyncSession, job_id: str, tag_id: str) -> None:
    result = await db.execute(
        select(JobRecord).options(selectinload(JobRecord.tags)).where(JobRecord.id == job_id)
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
    result = await db.execute(
        select(JobRecord).options(selectinload(JobRecord.tags)).where(JobRecord.id == job_id)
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
