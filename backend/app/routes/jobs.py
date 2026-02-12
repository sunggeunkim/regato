import asyncio
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from sse_starlette.sse import EventSourceResponse

from app.config import settings
from app.event_bus import event_bus
from app.models import Job, JobCreate, JobStatus, JobStore

router = APIRouter()
job_store = JobStore(settings.data_dir)


@router.post("/jobs")
async def create_job(
    youtube_url: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
):
    if not youtube_url and not file:
        raise HTTPException(status_code=400, detail="Provide youtube_url or file")

    job = Job(id=str(uuid.uuid4()))
    job_dir = settings.data_dir / "jobs" / job.id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    if youtube_url:
        job.source_type = "youtube"
        job.source_url = youtube_url
        source = youtube_url
    else:
        job.source_type = "upload"
        job.source_filename = file.filename
        video_path = job_dir / "source.mp4"
        with open(video_path, "wb") as f:
            content = await file.read()
            f.write(content)
        source = str(video_path)

    job_store.save(job)

    # Import here to avoid circular imports
    from app.services.pipeline import run_pipeline

    asyncio.create_task(run_pipeline(job.id, source))

    return {"job_id": job.id, "status": job.status}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    job = job_store.load(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str):
    job = job_store.load(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    queue = event_bus.subscribe(job_id)

    async def event_generator():
        try:
            while True:
                msg = await queue.get()
                yield {
                    "event": msg["event"],
                    "data": json.dumps(msg["data"]),
                }
                if msg["event"] in ("complete", "error"):
                    break
        finally:
            event_bus.unsubscribe(job_id, queue)

    return EventSourceResponse(event_generator())


@router.get("/jobs")
async def list_jobs():
    jobs = job_store.list_jobs()
    return {"jobs": jobs}
