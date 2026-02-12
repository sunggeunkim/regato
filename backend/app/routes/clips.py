from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.config import settings
from app.database import get_db
from app.db_models import User
from app.job_repository import get_job

router = APIRouter()


@router.get("/jobs/{job_id}/clips")
async def get_clips(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")

    return {
        "clips": [
            {
                "index": c.index,
                "title": c.title,
                "description": c.description,
                "start_time": c.start_time,
                "end_time": c.end_time,
                "duration": c.duration,
                "virality_score": c.virality_score,
                "reasoning": c.reasoning,
                "preview_url": c.preview_url,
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
            for c in sorted(job.clips, key=lambda x: x.index)
        ]
    }


@router.get("/clips/{job_id}/{filename}")
async def download_clip(
    job_id: str,
    filename: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")

    clip_path = settings.data_dir / "jobs" / job_id / "clips" / filename
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip not found")
    return FileResponse(
        path=clip_path,
        media_type="video/mp4",
        filename=filename,
    )
