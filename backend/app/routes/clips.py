from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.models import JobStore

router = APIRouter()
job_store = JobStore(settings.data_dir)


@router.get("/jobs/{job_id}/clips")
async def get_clips(job_id: str):
    job = job_store.load(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"clips": job.clips}


@router.get("/clips/{job_id}/{filename}")
async def download_clip(job_id: str, filename: str):
    clip_path = settings.data_dir / "jobs" / job_id / "clips" / filename
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip not found")
    return FileResponse(
        path=clip_path,
        media_type="video/mp4",
        filename=filename,
    )
