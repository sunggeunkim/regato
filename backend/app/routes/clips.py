import io
import json
import re
import zipfile

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_job, require_approved
from app.config import settings
from app.database import get_db
from app.db_models import ClipExportRecord, User
from app.job_repository import get_clip, get_job, update_clip
from app.models import Word
from app.services import captioner, exporter
from app.services.storage import r2_download_if_missing, r2_presigned_url, r2_upload
from app.worker import run_in_thread

router = APIRouter()


@router.get("/jobs/{job_id}/clips")
async def get_clips(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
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


@router.get("/jobs/{job_id}/download")
async def batch_download_clips(
    job_id: str,
    platforms: str | None = None,
    clip_indices: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Parse filters
    platform_filter = None
    if platforms:
        platform_filter = set(p.strip() for p in platforms.split(",") if p.strip())

    index_filter = None
    if clip_indices:
        try:
            index_filter = set(int(i.strip()) for i in clip_indices.split(",") if i.strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="clip_indices must be comma-separated integers")

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    buffer = io.BytesIO()

    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as zf:
        for clip in sorted(job.clips, key=lambda x: x.index):
            if index_filter is not None and clip.index not in index_filter:
                continue

            # Sanitize clip title for filename
            safe_title = re.sub(r'[^\w\s-]', '', clip.title)[:50].strip() or f"clip_{clip.index}"

            for export in clip.exports:
                if platform_filter and export.platform not in platform_filter:
                    continue

                file_path = clips_dir / export.filename
                r2_download_if_missing(
                    f"jobs/{job_id}/clips/{export.filename}",
                    file_path,
                )
                if file_path.exists():
                    archive_name = f"{safe_title}_{export.platform}.mp4"
                    zf.write(file_path, archive_name)

    buffer.seek(0)

    job_title = re.sub(r'[^\w\s-]', '', job.title or "clips")[:50].strip() or "clips"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{job_title}_{job_id[:8]}.zip"'
        },
    )


@router.patch("/clips/{clip_id}")
async def update_clip_endpoint(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    allowed_fields = {"title", "description"}
    updates = {k: v for k, v in body.items() if k in allowed_fields}
    if updates:
        await update_clip(db, clip_id, **updates)
        await db.commit()

    clip = await get_clip(db, clip_id)
    return {
        "id": clip.id,
        "title": clip.title,
        "description": clip.description,
        "start_time": clip.start_time,
        "end_time": clip.end_time,
        "duration": clip.duration,
        "virality_score": clip.virality_score,
    }


@router.post("/clips/{clip_id}/trim")
async def trim_clip_endpoint(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    start_time = body.get("start_time")
    end_time = body.get("end_time")
    if start_time is None or end_time is None:
        raise HTTPException(status_code=400, detail="start_time and end_time required")
    if float(end_time) <= float(start_time):
        raise HTTPException(status_code=400, detail="end_time must be greater than start_time")

    await update_clip(db, clip_id,
        start_time=float(start_time),
        end_time=float(end_time),
        duration=float(end_time) - float(start_time),
    )
    await db.commit()

    return {"id": clip_id, "start_time": float(start_time), "end_time": float(end_time), "status": "trimmed"}


@router.post("/clips/{clip_id}/re-caption")
async def re_caption_clip(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Find the cropped source file
    cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
    if not cropped_path.exists():
        raise HTTPException(status_code=400, detail="Cropped video file not found")

    # Read transcript
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    if not transcript_path.exists():
        raise HTTPException(status_code=400, detail="Transcript not available")

    transcript_data = json.loads(transcript_path.read_text())

    # Get words in the clip's time range from all segments
    clip_words = []
    for seg in transcript_data.get("segments", []):
        for w in seg.get("words", []):
            if w["start"] >= clip.start_time and w["end"] <= clip.end_time:
                clip_words.append(Word(text=w["text"], start=w["start"], end=w["end"]))

    # Determine caption style (use override from body or job's original)
    caption_style = body.get("caption_style")
    if caption_style is None and job.caption_style:
        caption_style = json.loads(job.caption_style)

    # Re-burn captions
    captioned_path = clips_dir / f"{clip_name}_captioned.mp4"
    await run_in_thread(
        captioner.burn_captions, cropped_path, clip_words, captioned_path,
        caption_style,
    )
    r2_upload(captioned_path, f"jobs/{job_id}/clips/{clip_name}_captioned.mp4")

    # Re-export for each platform
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform,
            captioned_path, platform, export_path,
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        r2_upload(export_path, f"jobs/{job_id}/clips/{export_filename}")

        # Update existing export record or create new one
        existing = None
        for e in clip.exports:
            if e.platform == platform:
                existing = e
                break

        if existing:
            existing.filename = export_filename
            existing.file_size_bytes = file_size
            existing.download_url = f"/api/clips/{job_id}/{export_filename}"
        else:
            new_export = ClipExportRecord(
                clip_id=clip_id,
                platform=platform,
                filename=export_filename,
                file_size_bytes=file_size,
                download_url=f"/api/clips/{job_id}/{export_filename}",
            )
            db.add(new_export)

        exports.append({
            "platform": platform,
            "filename": export_filename,
            "file_size_bytes": file_size,
            "download_url": f"/api/clips/{job_id}/{export_filename}",
        })

    await db.commit()

    return {
        "id": clip_id,
        "status": "re-captioned",
        "exports": exports,
    }


@router.post("/clips/{clip_id}/re-export")
async def re_export_clip(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    platforms = body.get("platforms", [])
    if not platforms:
        raise HTTPException(status_code=400, detail="platforms list required")

    return {"id": clip_id, "platforms": platforms, "status": "re-export queued"}


@router.post("/clips/{clip_id}/suggest-caption")
async def suggest_caption(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    platform = body.get("platform", "instagram")

    from app.services.caption_generator import generate_social_caption
    from app.worker import run_in_thread

    caption = await run_in_thread(generate_social_caption, clip.title, clip.description, platform)
    return {"caption": caption, "platform": platform}


@router.get("/clips/{job_id}/{filename}")
async def download_clip(
    job_id: str,
    filename: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    r2_key = f"jobs/{job_id}/clips/{filename}"
    presigned = r2_presigned_url(r2_key)
    if presigned:
        return RedirectResponse(url=presigned)

    clip_path = settings.data_dir / "jobs" / job_id / "clips" / filename
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip not found")
    return FileResponse(
        path=clip_path,
        media_type="video/mp4",
        filename=filename,
    )
