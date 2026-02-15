from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import (
    ClipExportRecord,
    ClipRecord,
    JobRecord,
    PipelineMetric,
    Project,
    User,
)

router = APIRouter()


@router.get("/analytics/overview")
async def analytics_overview(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Total jobs for user
    result = await db.execute(
        select(func.count(JobRecord.id)).where(JobRecord.user_id == user.id)
    )
    total_jobs = result.scalar() or 0

    # Total clips for user
    result = await db.execute(
        select(func.count(ClipRecord.id))
        .join(JobRecord, ClipRecord.job_id == JobRecord.id)
        .where(JobRecord.user_id == user.id)
    )
    total_clips = result.scalar() or 0

    # Total storage usage (sum of clip export file sizes)
    result = await db.execute(
        select(func.coalesce(func.sum(ClipExportRecord.file_size_bytes), 0))
        .join(ClipRecord, ClipExportRecord.clip_id == ClipRecord.id)
        .join(JobRecord, ClipRecord.job_id == JobRecord.id)
        .where(JobRecord.user_id == user.id)
    )
    total_storage_bytes = result.scalar() or 0

    # Jobs by status
    result = await db.execute(
        select(JobRecord.status, func.count(JobRecord.id))
        .where(JobRecord.user_id == user.id)
        .group_by(JobRecord.status)
    )
    jobs_by_status = dict(result.all())

    return {
        "total_jobs": total_jobs,
        "total_clips": total_clips,
        "total_storage_bytes": total_storage_bytes,
        "jobs_by_status": jobs_by_status,
    }


@router.get("/analytics/pipeline-times")
async def analytics_pipeline_times(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Average duration per pipeline stage for user's jobs
    result = await db.execute(
        select(
            PipelineMetric.stage,
            func.avg(PipelineMetric.duration_seconds).label("avg_seconds"),
            func.min(PipelineMetric.duration_seconds).label("min_seconds"),
            func.max(PipelineMetric.duration_seconds).label("max_seconds"),
            func.count(PipelineMetric.id).label("sample_count"),
        )
        .join(JobRecord, PipelineMetric.job_id == JobRecord.id)
        .where(
            JobRecord.user_id == user.id,
            PipelineMetric.duration_seconds.isnot(None),
        )
        .group_by(PipelineMetric.stage)
        .order_by(PipelineMetric.stage)
    )
    rows = result.all()

    return {
        "stages": [
            {
                "stage": row.stage,
                "avg_seconds": round(row.avg_seconds, 2) if row.avg_seconds else None,
                "min_seconds": round(row.min_seconds, 2) if row.min_seconds else None,
                "max_seconds": round(row.max_seconds, 2) if row.max_seconds else None,
                "sample_count": row.sample_count,
            }
            for row in rows
        ]
    }


@router.get("/analytics/storage")
async def analytics_storage(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Per-project storage breakdown
    result = await db.execute(
        select(
            Project.id,
            Project.name,
            func.coalesce(func.sum(ClipExportRecord.file_size_bytes), 0).label("storage_bytes"),
            func.count(ClipExportRecord.id).label("export_count"),
        )
        .join(JobRecord, JobRecord.project_id == Project.id)
        .join(ClipRecord, ClipRecord.job_id == JobRecord.id)
        .join(ClipExportRecord, ClipExportRecord.clip_id == ClipRecord.id)
        .where(Project.user_id == user.id)
        .group_by(Project.id, Project.name)
        .order_by(func.sum(ClipExportRecord.file_size_bytes).desc())
    )
    rows = result.all()

    return {
        "projects": [
            {
                "project_id": row.id,
                "project_name": row.name,
                "storage_bytes": row.storage_bytes,
                "export_count": row.export_count,
            }
            for row in rows
        ]
    }
