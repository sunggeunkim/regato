import asyncio
import io
import json
import logging
import re
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_job, can_write_project, require_approved
from app.config import settings
from app.database import get_db
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, User
from app.job_repository import add_clip, create_job, get_clip, get_job, update_clip, update_job
from app.models import Word
from app.services import captioner, cropper, exporter, extractor, merger, subtitle_generator
from app.services import storage_keys
from app.services.storage import get_storage_backend
from app.worker import run_in_thread

router = APIRouter()
logger = logging.getLogger(__name__)


# Version metadata helper functions
def _get_version_metadata_path(job_id: str, clip_name: str) -> Path:
    """Get path to version metadata file."""
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    return clips_dir / f"{clip_name}_versions.json"


def _load_version_metadata(job_id: str, clip_name: str) -> dict:
    """Load version metadata, return empty structure if doesn't exist."""
    path = _get_version_metadata_path(job_id, clip_name)
    get_storage_backend().download(storage_keys.clip_versions(job_id, clip_name), path)

    if path.exists():
        return json.loads(path.read_text())

    # Default structure
    return {
        "versions": [],
        "active_version": None
    }


def _save_version_metadata(job_id: str, clip_name: str, metadata: dict):
    """Save version metadata to file and R2."""
    path = _get_version_metadata_path(job_id, clip_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, indent=2))
    get_storage_backend().upload(path, storage_keys.clip_versions(job_id, clip_name))


def _sanitize_version_name(name: str) -> str:
    """Sanitize version name for use in filenames."""
    # Remove special chars, replace spaces with underscores, lowercase
    sanitized = re.sub(r'[^\w\s-]', '', name)
    sanitized = re.sub(r'[\s]+', '_', sanitized)
    return sanitized.lower()[:50]  # Max 50 chars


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
                "id": c.id,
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
                get_storage_backend().download(storage_keys.clip_export(job_id, export.filename), file_path)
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


@router.post("/clips/delete")
async def delete_clips_endpoint(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Delete one or more clips and their associated files."""
    clip_ids = body.get("clip_ids", [])
    if not isinstance(clip_ids, list) or len(clip_ids) < 1:
        raise HTTPException(status_code=400, detail="At least 1 clip_id is required")

    # Validate all clips exist and user has access
    clip_records = []
    for cid in clip_ids:
        clip = await get_clip(db, cid)
        if not clip:
            raise HTTPException(status_code=404, detail=f"Clip not found: {cid}")
        job = await get_job(db, clip.job_id)
        if not job or not await can_access_job(db, job, user):
            raise HTTPException(status_code=404, detail=f"Clip not found: {cid}")
        clip_records.append(clip)

    # Delete from database (CASCADE handles ClipExportRecord)
    for clip in clip_records:
        await db.delete(clip)
    await db.commit()

    # Clean up files for each clip
    for clip in clip_records:
        job_id = clip.job_id
        clip_name = f"clip_{clip.index + 1:03d}"
        clips_dir = settings.data_dir / "jobs" / job_id / "clips"

        # Delete all local files matching the clip prefix
        if clips_dir.exists():
            for f in clips_dir.glob(f"{clip_name}*"):
                f.unlink(missing_ok=True)

        # Delete all R2 objects matching the clip prefix
        get_storage_backend().delete_prefix(storage_keys.clip_prefix(job_id, clip_name))

    return {"ok": True, "deleted": len(clip_records)}


@router.post("/clips/merge")
async def merge_clips_endpoint(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip_ids = body.get("clip_ids", [])
    if not isinstance(clip_ids, list) or len(clip_ids) < 2:
        raise HTTPException(status_code=400, detail="At least 2 clip_ids are required")

    title = body.get("title", "Merged clip")
    transition = body.get("transition", "none")
    transition_duration = body.get("transition_duration", 0.5)
    platforms = body.get("platforms", "instagram,youtube,tiktok")
    project_id = body.get("project_id")

    # Map API transition names to merger service names
    if transition not in ("none", "fade", "dissolve"):
        raise HTTPException(status_code=400, detail="transition must be 'none', 'fade', or 'dissolve'")

    # Map to merger service: none->cut, fade/dissolve->crossfade
    merger_transition = "cut" if transition == "none" else "crossfade"
    fade_duration = transition_duration if transition in ("fade", "dissolve") else 0.5

    if not isinstance(fade_duration, (int, float)) or fade_duration < 0.1 or fade_duration > 2.0:
        raise HTTPException(status_code=400, detail="fade_duration must be between 0.1 and 2.0")

    # Validate and normalize platforms
    valid_platforms = {"instagram", "youtube", "tiktok", "universal"}
    if isinstance(platforms, list):
        platforms = ",".join(platforms)
    platform_list = [p.strip() for p in platforms.split(",") if p.strip()]
    invalid = set(platform_list) - valid_platforms
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
    if not platform_list:
        raise HTTPException(status_code=400, detail="At least one platform is required")
    platforms = ",".join(platform_list)

    # Validate project access
    if project_id:
        if not await can_write_project(db, project_id, user):
            raise HTTPException(status_code=400, detail="Project not found")

    # Validate all clips exist and user has access, collect clip file paths
    clip_records = []
    for cid in clip_ids:
        clip = await get_clip(db, cid)
        if not clip:
            raise HTTPException(status_code=400, detail=f"Clip not found: {cid}")
        job = await get_job(db, clip.job_id)
        if not job or not await can_access_job(db, job, user):
            raise HTTPException(status_code=400, detail=f"Clip not found: {cid}")
        clip_records.append(clip)

    # Create a new job for the merge
    job_id = str(uuid.uuid4())
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    job = await create_job(
        db,
        job_id=job_id,
        user_id=user.id,
        source_type="merge",
        project_id=project_id,
        title=title,
        platforms=platforms,
        mode="merge",
    )
    await db.commit()

    # Launch merge pipeline as background task
    asyncio.create_task(
        _run_merge_pipeline(
            job_id=job_id,
            clip_records=[(c.job_id, c.index) for c in clip_records],
            transition=merger_transition,
            fade_duration=float(fade_duration),
            platforms=platform_list,
        )
    )

    return {"job_id": job_id, "status": "queued"}


async def _run_merge_pipeline(
    job_id: str,
    clip_records: list[tuple[str, int]],
    transition: str,
    fade_duration: float,
    platforms: list[str],
):
    """Background task that runs the merge pipeline."""
    from app.database import AsyncSessionLocal
    from app.event_bus import event_bus

    try:
        # Update job status
        async with AsyncSessionLocal() as db:
            await update_job(db, job_id, status="processing", progress_percent=10,
                             progress_message="Collecting source clips...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 10, "message": "Collecting source clips..."})

        # Collect clip file paths (use the captioned version for best quality)
        clip_paths = []
        for source_job_id, clip_index in clip_records:
            clip_name = f"clip_{clip_index + 1:03d}"
            # Prefer captioned, fall back to cropped, fall back to raw clip
            for suffix in ["_captioned.mp4", "_cropped.mp4", ".mp4"]:
                candidate = settings.data_dir / "jobs" / source_job_id / "clips" / f"{clip_name}{suffix}"
                get_storage_backend().download(f"jobs/{source_job_id}/clips/{clip_name}{suffix}", candidate)
                if candidate.exists():
                    clip_paths.append(candidate)
                    break
            else:
                raise FileNotFoundError(f"No clip file found for job {source_job_id} clip index {clip_index}")

        # Run merge
        async with AsyncSessionLocal() as db:
            await update_job(db, job_id, progress_percent=30,
                             progress_message="Merging clips...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 30, "message": "Merging clips..."})

        job_dir = settings.data_dir / "jobs" / job_id
        merged_path = job_dir / "clips" / "merged.mp4"
        await run_in_thread(
            merger.merge_clips, clip_paths, merged_path, transition, fade_duration
        )
        get_storage_backend().upload(merged_path, storage_keys.clip_merged(job_id))

        # Export for each platform
        async with AsyncSessionLocal() as db:
            await update_job(db, job_id, progress_percent=60,
                             progress_message="Exporting for platforms...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 60, "message": "Exporting for platforms..."})

        exports_data = []
        for platform in platforms:
            export_filename = f"merged_{platform}.mp4"
            export_path = job_dir / "clips" / export_filename
            await run_in_thread(
                exporter.export_for_platform, merged_path, platform, export_path
            )
            file_size = export_path.stat().st_size if export_path.exists() else 0
            get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))
            exports_data.append({
                "platform": platform,
                "filename": export_filename,
                "file_size_bytes": file_size,
                "download_url": f"/api/clips/{job_id}/{export_filename}",
            })

        # Calculate total duration from merged file
        total_duration = 0
        try:
            total_duration = await run_in_thread(merger._get_duration, merged_path)
        except Exception:
            pass

        # Create clip record
        async with AsyncSessionLocal() as db:
            await add_clip(db, job_id, {
                "index": 0,
                "title": "Merged clip",
                "description": f"Merged from {len(clip_records)} clips",
                "start_time": 0,
                "end_time": total_duration,
                "duration": total_duration,
                "virality_score": 0,
                "reasoning": "Merged clip",
                "preview_url": "",
                "exports": exports_data,
            })
            await update_job(db, job_id,
                             status="complete",
                             progress_percent=100,
                             progress_message="Merge complete")
            await db.commit()

        event_bus.publish(job_id, "complete", {"percent": 100, "message": "Merge complete"})

    except Exception as e:
        async with AsyncSessionLocal() as db:
            await update_job(db, job_id, status="failed", error=str(e))
            await db.commit()
        event_bus.publish(job_id, "error", {"message": str(e)})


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

    start_time = float(start_time)
    end_time = float(end_time)

    if end_time <= start_time:
        raise HTTPException(status_code=400, detail="end_time must be greater than start_time")
    if end_time - start_time < 1.0:
        raise HTTPException(status_code=400, detail="Minimum clip duration is 1 second")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Find source video
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    get_storage_backend().download(storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=400, detail="Source video not found")

    # Re-extract clip from source video
    extracted_path = clips_dir / f"{clip_name}.mp4"
    await run_in_thread(
        extractor.extract_clip, source_path, start_time, end_time, extracted_path
    )
    get_storage_backend().upload(extracted_path, storage_keys.clip_extracted(job_id, clip_name))

    # Re-crop to vertical
    cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
    await run_in_thread(cropper.crop_to_vertical, extracted_path, cropped_path)
    get_storage_backend().upload(cropped_path, storage_keys.clip_cropped(job_id, clip_name))

    # Skip caption burning - subtitles available as separate download

    # Re-export for each platform (without burning captions)
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform, cropped_path, platform, export_path
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))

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

    # Update clip metadata
    await update_clip(db, clip_id,
        start_time=start_time,
        end_time=end_time,
        duration=end_time - start_time,
    )
    await db.commit()

    return {
        "id": clip_id,
        "start_time": start_time,
        "end_time": end_time,
        "duration": end_time - start_time,
        "status": "trimmed",
        "exports": exports,
    }


def _load_clip_transcript_words(job_id: str, clip_index: int, start_time: float, end_time: float) -> list[Word]:
    """Load transcript words for a clip, checking for clip-specific override first."""
    clip_name = f"clip_{clip_index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Check for clip-specific transcript override
    clip_transcript_path = clips_dir / f"{clip_name}_transcript.json"
    get_storage_backend().download(storage_keys.clip_transcript(job_id, clip_name), clip_transcript_path)

    if clip_transcript_path.exists():
        # Use clip-specific edited transcript (may contain context words beyond clip boundaries)
        clip_transcript_data = json.loads(clip_transcript_path.read_text())
        all_words = clip_transcript_data.get("words", [])
        # Filter to clip boundaries (editor saves ±30s context words)
        words = [w for w in all_words if w["end"] > start_time and w["start"] < end_time]
        logger.info(f"Loaded clip-specific transcript for {clip_name}: {len(words)} words (filtered from {len(all_words)})")
        return [Word(text=w["text"], start=w["start"], end=w["end"]) for w in words]

    # Fall back to original transcript
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    get_storage_backend().download(storage_keys.job_transcript(job_id), transcript_path)

    if not transcript_path.exists():
        return []

    transcript_data = json.loads(transcript_path.read_text())
    clip_words = []
    for seg in transcript_data.get("segments", []):
        for w in seg.get("words", []):
            # Include word if it overlaps with the clip's time range
            if w["end"] > start_time and w["start"] < end_time:
                clip_words.append(Word(text=w["text"], start=w["start"], end=w["end"]))

    return clip_words


@router.get("/clips/{clip_id}/transcript")
async def get_clip_transcript(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    clip_words = _load_clip_transcript_words(job.id, clip.index, clip.start_time, clip.end_time)

    return {
        "words": [{"text": w.text, "start": w.start, "end": w.end} for w in clip_words]
    }


@router.post("/clips/{clip_id}/edit-transcript")
async def edit_clip_transcript(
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

    words = body.get("words", [])
    if not isinstance(words, list):
        raise HTTPException(status_code=400, detail="words must be an array")

    if not words:
        raise HTTPException(status_code=400, detail="Cannot save empty transcript. Please provide at least one word.")

    # Validate words structure
    for w in words:
        if not isinstance(w, dict) or "text" not in w or "start" not in w or "end" not in w:
            raise HTTPException(status_code=400, detail="Each word must have text, start, and end")

    logger.info(f"Editing transcript for clip {clip_id}: received {len(words)} words")
    if words:
        logger.debug(f"First word: {words[0]}, Last word: {words[-1]}")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    # Save clip-specific transcript override
    clip_transcript_path = clips_dir / f"{clip_name}_transcript.json"
    clip_transcript_data = {"words": words}
    clip_transcript_path.write_text(json.dumps(clip_transcript_data, indent=2))
    logger.info(f"Saved clip transcript to {clip_transcript_path} ({len(words)} words)")
    get_storage_backend().upload(clip_transcript_path, storage_keys.clip_transcript(job_id, clip_name))

    # Find the cropped source file
    cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
    get_storage_backend().download(storage_keys.clip_cropped(job_id, clip_name), cropped_path)
    if not cropped_path.exists():
        raise HTTPException(status_code=400, detail="Cropped video file not found")

    # Skip caption burning - subtitles available as separate download
    # The edited transcript is saved and will be used for subtitle file generation

    # Re-export for each platform (without burning captions)
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform, cropped_path, platform, export_path
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))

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
    get_storage_backend().download(storage_keys.clip_cropped(job_id, clip_name), cropped_path)
    if not cropped_path.exists():
        raise HTTPException(status_code=400, detail="Cropped video file not found")

    # Skip caption burning - subtitles available as separate download
    # Note: This endpoint now just re-exports the clip without burning captions

    # Re-export for each platform
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform,
            cropped_path, platform, export_path,
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))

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


@router.post("/clips/{clip_id}/split")
async def split_clip_endpoint(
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

    split_time = body.get("split_time")
    if split_time is None:
        raise HTTPException(status_code=400, detail="split_time is required")

    split_time = float(split_time)

    if split_time <= clip.start_time + 0.5:
        raise HTTPException(
            status_code=400,
            detail="split_time must be at least 0.5 seconds after clip start",
        )
    if split_time >= clip.end_time - 0.5:
        raise HTTPException(
            status_code=400,
            detail="split_time must be at least 0.5 seconds before clip end",
        )

    job_id = clip.job_id
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Find source video
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    get_storage_backend().download(storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=400, detail="Source video not found")

    # Load transcript words
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    get_storage_backend().download(storage_keys.job_transcript(job_id), transcript_path)
    transcript_data = None
    if transcript_path.exists():
        transcript_data = json.loads(transcript_path.read_text())

    caption_style = None
    if job.caption_style:
        caption_style = json.loads(job.caption_style)

    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]

    # Determine new clip index (max existing index + 1)
    max_index = max((c.index for c in job.clips), default=-1)
    new_index = max_index + 1

    # Define the two halves
    halves = [
        {"start": clip.start_time, "end": split_time, "index": clip.index, "clip_id": clip_id, "is_original": True},
        {"start": split_time, "end": clip.end_time, "index": new_index, "clip_id": None, "is_original": False},
    ]

    result_clips = []

    for half in halves:
        h_start = half["start"]
        h_end = half["end"]
        h_index = half["index"]
        clip_name = f"clip_{h_index + 1:03d}"

        # Extract
        extracted_path = clips_dir / f"{clip_name}.mp4"
        await run_in_thread(
            extractor.extract_clip, source_path, h_start, h_end, extracted_path
        )
        get_storage_backend().upload(extracted_path, storage_keys.clip_extracted(job_id, clip_name))

        # Crop
        cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
        await run_in_thread(cropper.crop_to_vertical, extracted_path, cropped_path)
        get_storage_backend().upload(cropped_path, storage_keys.clip_cropped(job_id, clip_name))

        # Skip caption burning - subtitles available as separate download

        # Export
        exports_data = []
        for platform in target_platforms:
            export_filename = f"{clip_name}_{platform}.mp4"
            export_path = clips_dir / export_filename
            await run_in_thread(
                exporter.export_for_platform, cropped_path, platform, export_path
            )
            file_size = export_path.stat().st_size if export_path.exists() else 0
            get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))
            exports_data.append({
                "platform": platform,
                "filename": export_filename,
                "file_size_bytes": file_size,
                "download_url": f"/api/clips/{job_id}/{export_filename}",
            })

        if half["is_original"]:
            # Update the original clip
            await update_clip(db, clip_id,
                start_time=h_start,
                end_time=h_end,
                duration=h_end - h_start,
            )
            # Update export records
            for exp_data in exports_data:
                existing = None
                for e in clip.exports:
                    if e.platform == exp_data["platform"]:
                        existing = e
                        break
                if existing:
                    existing.filename = exp_data["filename"]
                    existing.file_size_bytes = exp_data["file_size_bytes"]
                    existing.download_url = exp_data["download_url"]
                else:
                    db.add(ClipExportRecord(
                        clip_id=clip_id,
                        platform=exp_data["platform"],
                        filename=exp_data["filename"],
                        file_size_bytes=exp_data["file_size_bytes"],
                        download_url=exp_data["download_url"],
                    ))

            result_clips.append({
                "id": clip_id,
                "index": h_index,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_end - h_start,
                "exports": exports_data,
            })
        else:
            # Create new clip record
            new_clip = await add_clip(db, job_id, {
                "index": h_index,
                "title": f"{clip.title} (part 2)",
                "description": clip.description,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_end - h_start,
                "virality_score": clip.virality_score,
                "reasoning": clip.reasoning,
                "preview_url": "",
                "exports": exports_data,
            })
            result_clips.append({
                "id": new_clip.id,
                "index": h_index,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_end - h_start,
                "exports": exports_data,
            })

    await db.commit()

    return {
        "status": "split",
        "clips": result_clips,
    }


@router.get("/jobs/{job_id}/source-video")
async def get_source_video(
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    source_key = storage_keys.job_source(job_id)
    streamed = get_storage_backend().stream(source_key, request.headers.get("range"))
    if streamed is not None:
        return streamed

    # Fall back to local file
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    get_storage_backend().download(source_key, source_path)
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source video not found")

    return FileResponse(
        path=source_path,
        media_type="video/mp4",
        filename=f"source_{job_id[:8]}.mp4",
    )


@router.get("/jobs/{job_id}/frame")
async def get_frame(
    job_id: str,
    t: float = 0,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    get_storage_backend().download(storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source video not found")

    if t < 0:
        raise HTTPException(status_code=400, detail="t must be non-negative")

    # Extract a single frame as JPEG using ffmpeg
    frame_dir = settings.data_dir / "jobs" / job_id / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frame_path = frame_dir / f"frame_{t:.3f}.jpg"

    await run_in_thread(
        _extract_frame, source_path, t, frame_path
    )

    if not frame_path.exists():
        raise HTTPException(status_code=400, detail="Could not extract frame")

    return FileResponse(
        path=frame_path,
        media_type="image/jpeg",
        filename=f"frame_{t:.3f}.jpg",
    )


def _extract_frame(source_path, t, output_path):
    """Extract a single frame at time t from the source video."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", str(t),
            "-i", str(source_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )


@router.get("/clips/{clip_id}/caption-style")
async def get_clip_caption_style(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get caption style for a clip (clip-specific override or job default)."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Check for clip-specific style
    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    style_path = clips_dir / f"{clip_name}_caption_style.json"

    get_storage_backend().download(storage_keys.clip_caption_style(job_id, clip_name), style_path)

    if style_path.exists():
        caption_style = json.loads(style_path.read_text())
        return {"caption_style": caption_style, "source": "clip"}

    # Fallback to job default
    if job.caption_style:
        caption_style = json.loads(job.caption_style)
        return {"caption_style": caption_style, "source": "job"}

    # No style configured
    raise HTTPException(status_code=404, detail="No caption style configured")


@router.post("/clips/{clip_id}/caption-style")
async def save_clip_caption_style(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Save clip-specific caption style override."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    caption_style = body.get("caption_style")
    if not isinstance(caption_style, dict):
        raise HTTPException(status_code=400, detail="caption_style must be an object")

    # Validate against CaptionStyle model
    from app.models import CaptionStyle
    try:
        CaptionStyle.model_validate(caption_style)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid caption style: {e}")

    # Save to file: clip_XXX_caption_style.json
    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    style_path = clips_dir / f"{clip_name}_caption_style.json"
    style_path.write_text(json.dumps(caption_style, indent=2))
    get_storage_backend().upload(style_path, storage_keys.clip_caption_style(job_id, clip_name))

    logger.info(f"Saved caption style for {clip_name}")
    return {"ok": True}


@router.post("/clips/{clip_id}/generate-captioned-edit")
async def generate_captioned_edit(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Generate a named version with current edits (optionally with burned-in captions)."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Get parameters from request body
    version_name = body.get("version_name", "").strip()
    if not version_name:
        raise HTTPException(status_code=400, detail="version_name is required")

    burn_captions = body.get("burn_captions", True)  # Default to True for backward compatibility

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Load version metadata
    metadata = _load_version_metadata(job_id, clip_name)

    # Check uniqueness
    existing_names = [v["name"] for v in metadata["versions"]]
    if version_name in existing_names:
        raise HTTPException(status_code=400, detail=f"Version name '{version_name}' already exists. Please choose a unique name.")

    # Sanitize name for filename
    safe_name = _sanitize_version_name(version_name)

    # Load cropped video
    cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
    get_storage_backend().download(storage_keys.clip_cropped(job_id, clip_name), cropped_path)
    if not cropped_path.exists():
        raise HTTPException(status_code=400, detail="Cropped video not found")

    # Load transcript words (uses edited version if exists, otherwise original)
    words = _load_clip_transcript_words(job_id, clip.index, clip.start_time, clip.end_time)
    if not words:
        raise HTTPException(status_code=400, detail="No transcript available")

    # Adjust timestamps relative to clip start (cropped video starts at 0:00)
    words = [
        Word(text=w.text, start=w.start - clip.start_time, end=w.end - clip.start_time)
        for w in words
    ]

    # Load caption style (clip-specific or job default)
    clip_style_path = clips_dir / f"{clip_name}_caption_style.json"
    get_storage_backend().download(storage_keys.clip_caption_style(job_id, clip_name), clip_style_path)

    if clip_style_path.exists():
        caption_style = json.loads(clip_style_path.read_text())
    else:
        caption_style = json.loads(job.caption_style) if job.caption_style else None

    # Generate BOTH captioned and clean versions
    captioned_filename = f"{clip_name}_captioned_{safe_name}.mp4"
    clean_filename = f"{clip_name}_clean_{safe_name}.mp4"

    # Generate captioned version
    captioned_path = clips_dir / captioned_filename
    await run_in_thread(
        captioner.burn_captions,
        cropped_path,
        words,
        captioned_path,
        caption_style,
    )
    get_storage_backend().upload(captioned_path, storage_keys.clip_export(job_id, captioned_filename))
    logger.info(f"Created captioned version '{version_name}' for {clip_name}")

    # Generate clean version (copy of cropped video)
    clean_path = clips_dir / clean_filename
    shutil.copy(cropped_path, clean_path)
    get_storage_backend().upload(clean_path, storage_keys.clip_export(job_id, clean_filename))
    logger.info(f"Created clean version '{version_name}' for {clip_name}")

    # Save versioned transcript
    transcript_filename = f"{clip_name}_transcript_{safe_name}.json"
    transcript_path = clips_dir / transcript_filename
    transcript_path.write_text(json.dumps({"words": [{"text": w.text, "start": w.start, "end": w.end} for w in words]}, indent=2))
    get_storage_backend().upload(transcript_path, storage_keys.clip_export(job_id, transcript_filename))

    # Save versioned caption style if exists
    style_filename = None
    if clip_style_path.exists():
        style_filename = f"{clip_name}_caption_style_{safe_name}.json"
        style_versioned_path = clips_dir / style_filename
        style_versioned_path.write_text(clip_style_path.read_text())
        get_storage_backend().upload(style_versioned_path, storage_keys.clip_export(job_id, style_filename))

    # Add to version metadata
    version_entry = {
        "name": version_name,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "captioned_filename": captioned_filename,  # Filename with captions
        "clean_filename": clean_filename,  # Filename without captions
        "transcript_filename": transcript_filename,
        "caption_style_filename": style_filename,
        "boundaries": {
            "start_time": clip.start_time,
            "end_time": clip.end_time
        }
    }
    metadata["versions"].append(version_entry)
    metadata["active_version"] = version_name  # Set as active

    # Save metadata
    _save_version_metadata(job_id, clip_name, metadata)

    return {
        "ok": True,
        "version_name": version_name,
        "captioned_filename": captioned_filename,
        "clean_filename": clean_filename,
        "captioned_url": f"/api/clips/{job_id}/{captioned_filename}",
        "clean_url": f"/api/clips/{job_id}/{clean_filename}",
    }


@router.get("/clips/{clip_id}/versions")
async def list_clip_versions(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """List all saved versions for a clip."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = _load_version_metadata(job_id, clip_name)

    # Auto-migrate original captioned version if no versions exist yet
    if len(metadata["versions"]) == 0:
        original_captioned_path = clips_dir / f"{clip_name}_captioned.mp4"
        get_storage_backend().download(storage_keys.clip_captioned(job_id, clip_name), original_captioned_path)

        if original_captioned_path.exists():
            logger.info(f"Auto-migrating original captioned version for {clip_name}")

            # Check if original transcript exists (clip-specific edited version)
            original_transcript_path = clips_dir / f"{clip_name}_transcript.json"
            get_storage_backend().download(storage_keys.clip_transcript(job_id, clip_name), original_transcript_path)

            # If no clip-specific transcript, we'll reference the original job transcript
            # but we need to save it as a versioned file for consistency
            transcript_filename = f"{clip_name}_transcript_original.json"
            transcript_version_path = clips_dir / transcript_filename

            if original_transcript_path.exists():
                # Use edited transcript
                shutil.copy(original_transcript_path, transcript_version_path)
            else:
                # Extract from job transcript
                words = _load_clip_transcript_words(job_id, clip.index, clip.start_time, clip.end_time)
                transcript_version_path.write_text(json.dumps({
                    "words": [{"text": w.text, "start": w.start, "end": w.end} for w in words]
                }, indent=2))

            get_storage_backend().upload(transcript_version_path, storage_keys.clip_export(job_id, transcript_filename))

            # Check if original caption style exists
            style_filename = None
            original_style_path = clips_dir / f"{clip_name}_caption_style.json"
            get_storage_backend().download(storage_keys.clip_caption_style(job_id, clip_name), original_style_path)

            if original_style_path.exists():
                style_filename = f"{clip_name}_caption_style_original.json"
                style_version_path = clips_dir / style_filename
                shutil.copy(original_style_path, style_version_path)
                get_storage_backend().upload(style_version_path, storage_keys.clip_export(job_id, style_filename))

            # Get file creation time or use current time
            try:
                created_at = datetime.fromtimestamp(original_captioned_path.stat().st_mtime).isoformat() + "Z"
            except Exception:
                created_at = datetime.utcnow().isoformat() + "Z"

            # Create clean version for migration (copy cropped video)
            original_clean_filename = f"{clip_name}_clean_original.mp4"
            original_clean_path = clips_dir / original_clean_filename
            cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
            get_storage_backend().download(storage_keys.clip_cropped(job_id, clip_name), cropped_path)

            if cropped_path.exists():
                shutil.copy(cropped_path, original_clean_path)
                get_storage_backend().upload(original_clean_path, storage_keys.clip_export(job_id, original_clean_filename))

            # Create version entry for original
            original_version = {
                "name": "Original",
                "created_at": created_at,
                "captioned_filename": f"{clip_name}_captioned.mp4",
                "clean_filename": original_clean_filename,
                "transcript_filename": transcript_filename,
                "caption_style_filename": style_filename,
                "boundaries": {
                    "start_time": clip.start_time,
                    "end_time": clip.end_time
                }
            }

            metadata["versions"].append(original_version)
            metadata["active_version"] = "Original"

            # Save updated metadata
            _save_version_metadata(job_id, clip_name, metadata)

            logger.info(f"Successfully migrated original version for {clip_name}")

    return {
        "versions": metadata["versions"],
        "active_version": metadata["active_version"]
    }


@router.post("/clips/{clip_id}/active-version")
async def set_active_version(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Set which version is active for preview."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    version_name = body.get("version_name")
    if not version_name:
        raise HTTPException(status_code=400, detail="version_name is required")

    clip_name = f"clip_{clip.index + 1:03d}"
    metadata = _load_version_metadata(clip.job_id, clip_name)

    # Validate version exists
    if version_name not in [v["name"] for v in metadata["versions"]]:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Set as active
    metadata["active_version"] = version_name
    _save_version_metadata(clip.job_id, clip_name, metadata)

    return {"ok": True, "active_version": version_name}


@router.get("/clips/{clip_id}/version/{version_name}")
async def get_clip_version_data(
    clip_id: str,
    version_name: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get transcript, caption style, and boundaries for a specific version."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = _load_version_metadata(job_id, clip_name)

    # Find version
    version = next((v for v in metadata["versions"] if v["name"] == version_name), None)
    if not version:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Load transcript
    transcript_path = clips_dir / version["transcript_filename"]
    get_storage_backend().download(storage_keys.clip_export(job_id, version['transcript_filename']), transcript_path)
    words = json.loads(transcript_path.read_text())["words"] if transcript_path.exists() else []

    # Load caption style
    caption_style = None
    if version["caption_style_filename"]:
        style_path = clips_dir / version["caption_style_filename"]
        get_storage_backend().download(storage_keys.clip_export(job_id, version['caption_style_filename']), style_path)
        if style_path.exists():
            caption_style = json.loads(style_path.read_text())

    return {
        "version_name": version_name,
        "words": words,
        "caption_style": caption_style,
        "boundaries": version["boundaries"],
        "created_at": version["created_at"]
    }


@router.delete("/clips/{clip_id}/version/{version_name}")
async def delete_clip_version(
    clip_id: str,
    version_name: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Delete a saved version and its associated files."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = f"clip_{clip.index + 1:03d}"
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = _load_version_metadata(job_id, clip_name)

    # Find version entry by name
    version = next((v for v in metadata["versions"] if v["name"] == version_name), None)
    if not version:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Delete associated files (local + R2)
    file_keys = ["captioned_filename", "clean_filename", "transcript_filename", "caption_style_filename"]
    for key in file_keys:
        filename = version.get(key)
        if filename:
            local_path = clips_dir / filename
            local_path.unlink(missing_ok=True)
            get_storage_backend().delete(storage_keys.clip_export(job_id, filename))

    # Remove version from list
    metadata["versions"] = [v for v in metadata["versions"] if v["name"] != version_name]

    # If deleted version was the active one, fall back
    if metadata["active_version"] == version_name:
        if metadata["versions"]:
            metadata["active_version"] = metadata["versions"][-1]["name"]
        else:
            metadata["active_version"] = None

    _save_version_metadata(job_id, clip_name, metadata)

    return {
        "ok": True,
        "deleted_version": version_name,
        "active_version": metadata["active_version"],
        "versions_remaining": len(metadata["versions"]),
    }


@router.get("/clips/{clip_id}/subtitle")
async def download_clip_subtitle(
    clip_id: str,
    format: str = "srt",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Download subtitle file for a clip in SRT or VTT format."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = await get_job(db, clip.job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Validate format
    format = format.lower()
    if format not in ["srt", "vtt"]:
        raise HTTPException(status_code=400, detail="Format must be 'srt' or 'vtt'")

    # Load transcript words for this clip
    clip_name = f"clip_{clip.index + 1:03d}"
    job_id = clip.job_id

    # Try clip-specific transcript first
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clip_transcript_path = clips_dir / f"{clip_name}_transcript.json"

    if clip_transcript_path.exists():
        # Use clip-specific edited transcript
        clip_transcript_data = json.loads(clip_transcript_path.read_text())
        words = [Word(text=w["text"], start=w["start"], end=w["end"]) for w in clip_transcript_data.get("words", [])]
    else:
        # Fall back to original transcript
        transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
        get_storage_backend().download(storage_keys.job_transcript(job_id), transcript_path)

        if not transcript_path.exists():
            raise HTTPException(status_code=404, detail="Transcript not found")

        transcript_data = json.loads(transcript_path.read_text())
        all_words = [Word(text=w["text"], start=w["start"], end=w["end"]) for w in transcript_data.get("words", [])]

        # Filter words within clip time range
        words = [w for w in all_words if clip.start_time <= w.start <= clip.end_time]

        # Adjust timestamps to be relative to clip start
        words = [
            Word(text=w.text, start=w.start - clip.start_time, end=w.end - clip.start_time)
            for w in words
        ]

    if not words:
        raise HTTPException(status_code=404, detail="No transcript available for this clip")

    # Generate subtitle content
    if format == "srt":
        content = subtitle_generator.generate_srt(words)
        media_type = "application/x-subrip"
        extension = "srt"
    else:  # vtt
        content = subtitle_generator.generate_vtt(words)
        media_type = "text/vtt"
        extension = "vtt"

    # Create filename
    filename = f"{clip.title or clip_name}.{extension}".replace(" ", "_")

    # Return as downloadable file
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/clips/{job_id}/{filename}")
async def download_clip(
    job_id: str,
    filename: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Prevent path traversal
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    clip_key = storage_keys.clip_export(job_id, filename)
    streamed = get_storage_backend().stream(clip_key, request.headers.get("range"))
    if streamed is not None:
        return streamed

    clip_dir = (settings.data_dir / "jobs" / job_id / "clips").resolve()
    clip_path = (clip_dir / filename).resolve()
    if not str(clip_path).startswith(str(clip_dir) + "/"):
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Clip not found")

    response = FileResponse(
        path=clip_path,
        media_type="video/mp4",
        filename=filename,
    )
    # Prevent caching to ensure edited videos are always fresh
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response
