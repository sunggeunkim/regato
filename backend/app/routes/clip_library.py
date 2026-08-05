from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app import clip_repository
from app.auth import require_approved
from app.database import get_db
from app.db_models import User
from app.models import clean_url_for, poster_url_for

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
    clips, total = await clip_repository.search_clips(
        db,
        user_id=user.id,
        active_tenant_id=user.active_tenant_id,
        search=search,
        project_id=project_id,
        tag_id=tag_id,
        platform=platform,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        per_page=per_page,
    )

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
                "segments": [
                    {"start": s, "end": e} for s, e in c.resolved_segments
                ],
                "virality_score": c.virality_score,
                "preview_url": c.preview_url,
                "poster_url": poster_url_for(c),
                "clean_url": clean_url_for(c),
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
