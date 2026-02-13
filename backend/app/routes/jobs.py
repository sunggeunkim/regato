import asyncio
import json
import shutil
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.auth import require_approved
from app.config import settings
from app.database import get_db
from app.db_models import JobRecord, Project, PromptVersion, User
from app.event_bus import event_bus
from app.job_repository import clear_clips, create_job, get_job, list_user_jobs, update_job
from app.services.pipeline import request_cancel

router = APIRouter()


def _job_to_dict(job):
    return {
        "id": job.id,
        "title": job.title,
        "status": job.status,
        "created_at": job.created_at.isoformat(),
        "source_type": job.source_type,
        "source_url": job.source_url,
        "source_filename": job.source_filename,
        "progress_percent": job.progress_percent,
        "progress_message": job.progress_message,
        "error": job.error,
        "platforms": job.platforms.split(",") if job.platforms else [],
        "mode": getattr(job, "mode", None) or "ai",
        "prompt_version": {
            "id": job.prompt_version.id,
            "version": job.prompt_version.version,
            "min_clip_duration": job.prompt_version.min_clip_duration,
            "max_clip_duration": job.prompt_version.max_clip_duration,
        } if getattr(job, "prompt_version", None) else None,
        "manual_segments": json.loads(job.manual_segments) if getattr(job, "manual_segments", None) else None,
        "project": {
            "id": job.project.id,
            "name": job.project.name,
        } if job.project else None,
        "tags": [{"id": t.id, "name": t.name, "color": t.color} for t in job.tags],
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
        ],
    }


@router.post("/jobs")
async def create_job_endpoint(
    youtube_url: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    project_id: str | None = Form(default=None),
    title: str | None = Form(default=None),
    platforms: str | None = Form(default=None),
    mode: str = Form(default="ai"),
    manual_segments: str | None = Form(default=None),
    system_prompt: str | None = Form(default=None),
    min_clip_duration: int | None = Form(default=None),
    max_clip_duration: int | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    if not youtube_url and not file:
        raise HTTPException(status_code=400, detail="Provide youtube_url or file")
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")

    # Validate mode
    if mode not in ("ai", "manual"):
        raise HTTPException(status_code=400, detail="mode must be 'ai' or 'manual'")

    # Validate manual mode
    if mode == "manual":
        if not manual_segments:
            raise HTTPException(
                status_code=400,
                detail="manual_segments is required for manual mode",
            )
        try:
            segments = json.loads(manual_segments)
            if not isinstance(segments, list) or len(segments) == 0:
                raise ValueError
            for seg in segments:
                if "start" not in seg or "end" not in seg:
                    raise ValueError
                if float(seg["end"]) <= float(seg["start"]):
                    raise ValueError
        except (json.JSONDecodeError, ValueError, TypeError):
            raise HTTPException(
                status_code=400,
                detail="manual_segments must be a JSON array of {start, end} objects with end > start",
            )

    # Validate and normalize platforms
    valid_platforms = {"instagram", "youtube", "tiktok"}
    if platforms:
        platform_list = [p.strip() for p in platforms.split(",") if p.strip()]
        invalid = set(platform_list) - valid_platforms
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
        if not platform_list:
            raise HTTPException(status_code=400, detail="At least one platform is required")
        platforms = ",".join(platform_list)
    else:
        platforms = "instagram,youtube,tiktok"

    # Validate project belongs to user
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Project not found")

    # Handle prompt version (only for AI mode)
    prompt_version_id = None
    if mode == "ai" and system_prompt is not None:
        min_dur = min_clip_duration or 15
        max_dur = max_clip_duration or 60
        if min_dur >= max_dur:
            raise HTTPException(
                status_code=400,
                detail="min_clip_duration must be less than max_clip_duration",
            )

        # Auto-create a new prompt version
        from sqlalchemy import func as sa_func
        result = await db.execute(
            select(sa_func.coalesce(sa_func.max(PromptVersion.version), 0)).where(
                PromptVersion.project_id == project_id
            )
        )
        current_max = result.scalar()

        pv = PromptVersion(
            project_id=project_id,
            user_id=user.id,
            version=current_max + 1,
            system_prompt=system_prompt,
            min_clip_duration=min_dur,
            max_clip_duration=max_dur,
        )
        db.add(pv)
        await db.flush()
        prompt_version_id = pv.id

    job_id = str(uuid.uuid4())
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    if youtube_url:
        source_type = "youtube"
        source_url = youtube_url
        source_filename = None
        source = youtube_url
    else:
        source_type = "upload"
        source_url = None
        source_filename = file.filename
        video_path = job_dir / "source.mp4"
        with open(video_path, "wb") as f:
            content = await file.read()
            f.write(content)
        source = str(video_path)

    if not title and source_type == "upload":
        title = source_filename

    job = await create_job(
        db,
        job_id=job_id,
        user_id=user.id,
        source_type=source_type,
        project_id=project_id,
        source_url=source_url,
        source_filename=source_filename,
        title=title,
        platforms=platforms,
        mode=mode,
        prompt_version_id=prompt_version_id,
        manual_segments=manual_segments if mode == "manual" else None,
    )
    await db.commit()

    from app.services.pipeline import run_pipeline
    asyncio.create_task(run_pipeline(job.id, source))

    return {"job_id": job.id, "status": job.status}


@router.post("/jobs/assign-orphans")
async def assign_orphan_jobs(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")

    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Project not found")

    # Find all jobs without a project for this user
    result = await db.execute(
        select(JobRecord).where(
            JobRecord.user_id == user.id,
            JobRecord.project_id.is_(None),
        )
    )
    orphans = result.scalars().all()
    for job in orphans:
        job.project_id = project_id
    await db.commit()

    return {"assigned": len(orphans)}


@router.post("/jobs/{job_id}/retry")
async def retry_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in ("failed", "cancelled"):
        raise HTTPException(status_code=400, detail="Only failed or cancelled jobs can be retried")

    # Clear old clips from DB
    await clear_clips(db, job_id)

    # Reset job state
    await update_job(
        db, job_id,
        status="queued",
        error=None,
        progress_percent=0,
        progress_message="",
    )
    await db.commit()

    # Clean up clip files on disk
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    if clips_dir.exists():
        shutil.rmtree(clips_dir)
        clips_dir.mkdir()

    # Reconstruct source
    if job.source_type == "youtube":
        source = job.source_url
    else:
        source = str(settings.data_dir / "jobs" / job_id / "source.mp4")

    from app.services.pipeline import run_pipeline
    asyncio.create_task(run_pipeline(job_id, source))

    return {"job_id": job_id, "status": "queued"}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status in ("complete", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail="Job is not running")

    request_cancel(job_id)
    await update_job(db, job_id, status="cancelled", error="Cancelled by user")
    await db.commit()

    return {"job_id": job_id, "status": "cancelled"}


@router.patch("/jobs/{job_id}")
async def update_job_endpoint(
    job_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")

    if "project_id" in body:
        project_id = body["project_id"]
        result = await db.execute(
            select(Project).where(Project.id == project_id, Project.user_id == user.id)
        )
        if not result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="Project not found")
        await update_job(db, job_id, project_id=project_id)

    if "title" in body:
        await update_job(db, job_id, title=body["title"])

    await db.commit()
    job = await get_job(db, job_id)
    return _job_to_dict(job)


@router.delete("/jobs/{job_id}")
async def delete_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in ("complete", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail="Cannot delete a running job")

    await db.delete(job)
    await db.commit()

    # Clean up files on disk
    job_dir = settings.data_dir / "jobs" / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir)

    return {"ok": True}


@router.get("/jobs/{job_id}")
async def get_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_to_dict(job)


@router.get("/jobs/{job_id}/events")
async def job_events(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id and user.role != "admin":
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
async def list_jobs(
    project_id: str | None = None,
    tag: str | None = None,
    status: str | None = None,
    page: int = 1,
    per_page: int = 20,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    jobs, total = await list_user_jobs(
        db,
        user_id=user.id,
        project_id=project_id,
        tag_id=tag,
        status=status,
        page=page,
        per_page=per_page,
    )
    return {
        "jobs": [_job_to_dict(j) for j in jobs],
        "total": total,
        "page": page,
        "per_page": per_page,
    }
