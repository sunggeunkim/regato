from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import require_approved
from app.database import get_db
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project, User, job_tags

router = APIRouter()


@router.get("/clip-library")
async def search_clips(
    search: str | None = None,
    project_id: str | None = None,
    tag_id: str | None = None,
    platform: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str = Query(default="date", pattern="^(date|virality|duration)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = 1,
    per_page: int = 20,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Base query: clips from completed jobs owned by user OR shared in tenant
    ownership_conditions = [JobRecord.user_id == user.id]
    if user.active_tenant_id:
        tenant_project_ids_q = select(Project.id).where(Project.tenant_id == user.active_tenant_id)
        ownership_conditions.append(
            (JobRecord.shared_with_tenant == True) & JobRecord.project_id.in_(tenant_project_ids_q)
        )
    ownership_filter = or_(*ownership_conditions)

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

    # Search filter
    if search:
        search_filter = or_(
            ClipRecord.title.ilike(f"%{search}%"),
            ClipRecord.description.ilike(f"%{search}%"),
        )
        query = query.where(search_filter)
        count_query = count_query.where(search_filter)

    # Project filter
    if project_id:
        query = query.where(JobRecord.project_id == project_id)
        count_query = count_query.where(JobRecord.project_id == project_id)

    # Tag filter
    if tag_id:
        query = query.join(job_tags, JobRecord.id == job_tags.c.job_id).where(
            job_tags.c.tag_id == tag_id
        )
        count_query = count_query.join(job_tags, JobRecord.id == job_tags.c.job_id).where(
            job_tags.c.tag_id == tag_id
        )

    # Platform filter
    if platform:
        query = query.where(
            ClipRecord.id.in_(
                select(ClipExportRecord.clip_id).where(ClipExportRecord.platform == platform)
            )
        )
        count_query = count_query.where(
            ClipRecord.id.in_(
                select(ClipExportRecord.clip_id).where(ClipExportRecord.platform == platform)
            )
        )

    # Date range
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

    # Sort
    sort_column = {
        "date": ClipRecord.created_at,
        "virality": ClipRecord.virality_score,
        "duration": ClipRecord.duration,
    }.get(sort_by, ClipRecord.created_at)

    if sort_order == "asc":
        query = query.order_by(sort_column.asc())
    else:
        query = query.order_by(sort_column.desc())

    # Count
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Paginate
    query = query.offset((page - 1) * per_page).limit(per_page)

    result = await db.execute(query)
    clips = result.scalars().unique().all()

    return {
        "clips": [
            {
                "id": c.id,
                "job_id": c.job_id,
                "index": c.index,
                "title": c.title,
                "description": c.description,
                "start_time": c.start_time,
                "end_time": c.end_time,
                "duration": c.duration,
                "virality_score": c.virality_score,
                "preview_url": c.preview_url,
                "created_at": c.created_at.isoformat(),
                "job": {
                    "id": c.job.id,
                    "title": c.job.title,
                    "project": {
                        "id": c.job.project.id,
                        "name": c.job.project.name,
                    } if c.job.project else None,
                    "tags": [
                        {"id": t.id, "name": t.name, "color": t.color}
                        for t in c.job.tags
                    ],
                },
                "exports": [
                    {
                        "platform": e.platform,
                        "filename": e.filename,
                        "file_size_bytes": e.file_size_bytes,
                        "download_url": e.download_url,
                    }
                    for e in c.exports
                ],
            }
            for c in clips
        ],
        "total": total,
        "page": page,
        "per_page": per_page,
    }
