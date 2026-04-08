from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project, Tag, TenantMembership, job_tags, PipelineMetric


async def create_job(
    db: AsyncSession,
    job_id: str,
    user_id: str,
    source_type: str,
    project_id: str | None = None,
    source_url: str | None = None,
    source_filename: str | None = None,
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
) -> JobRecord:
    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type=source_type,
        source_url=source_url,
        source_filename=source_filename,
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

    # Scope jobs to the active tenant context
    if active_tenant_id:
        tenant_project_ids_q = select(Project.id).where(Project.tenant_id == active_tenant_id)
        # All jobs in this tenant's projects (visible to all tenant members)
        base_filter = JobRecord.project_id.in_(tenant_project_ids_q)
    else:
        # Personal mode: own jobs in personal projects (no tenant) or with no project
        personal_project_ids_q = select(Project.id).where(
            Project.user_id == user_id, Project.tenant_id.is_(None)
        )
        base_filter = (JobRecord.user_id == user_id) & (
            JobRecord.project_id.is_(None) | JobRecord.project_id.in_(personal_project_ids_q)
        )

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


async def clear_clips(db: AsyncSession, job_id: str) -> None:
    result = await db.execute(select(ClipRecord).where(ClipRecord.job_id == job_id))
    for clip in result.scalars().all():
        await db.delete(clip)
    await db.flush()


async def add_clip(db: AsyncSession, job_id: str, clip_data: dict) -> ClipRecord:
    exports_data = clip_data.pop("exports", [])
    clip = ClipRecord(job_id=job_id, **clip_data)
    db.add(clip)
    await db.flush()

    for exp in exports_data:
        export = ClipExportRecord(clip_id=clip.id, **exp)
        db.add(export)
    await db.flush()
    return clip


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


async def get_clip(db: AsyncSession, clip_id: str) -> ClipRecord | None:
    result = await db.execute(
        select(ClipRecord)
        .options(selectinload(ClipRecord.exports), selectinload(ClipRecord.job))
        .where(ClipRecord.id == clip_id)
    )
    return result.scalar_one_or_none()


async def update_clip(db: AsyncSession, clip_id: str, **kwargs) -> None:
    result = await db.execute(select(ClipRecord).where(ClipRecord.id == clip_id))
    clip = result.scalar_one_or_none()
    if not clip:
        return
    for key, value in kwargs.items():
        setattr(clip, key, value)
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
