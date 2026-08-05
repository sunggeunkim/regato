import asyncio
import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile, File
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_project, can_write_project, require_approved
from app.config import settings
from app.database import get_db, release_session
from app.db_models import Overlay, User
from app.services import http_cache, storage_keys
from app.services.ffmpeg_utils import probe_duration
from app.services.storage import (
    delete_in_thread,
    get_storage_backend,
    stream_in_thread,
    upload_in_thread,
)
from app.services.upload_io import UploadTooLargeError, stream_upload_to_disk

router = APIRouter()


def _detect_media_type(content_type: str | None) -> str:
    """Detect whether upload is image or video from content type."""
    if content_type and content_type.startswith("image/"):
        return "image"
    return "video"


@router.post("/projects/{project_id}/overlays")
async def upload_overlay(
    project_id: str,
    overlay_type: str = Form(...),
    duration: float = Form(default=2.0),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    if overlay_type not in ("intro", "outro"):
        raise HTTPException(status_code=400, detail="overlay_type must be 'intro' or 'outro'")

    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    media_type = _detect_media_type(file.content_type)

    # Save file
    overlay_dir = settings.data_dir / "projects" / project_id / "overlays"
    overlay_dir.mkdir(parents=True, exist_ok=True)

    file_id = str(uuid.uuid4())
    safe_name = file.filename.replace("/", "_").replace("\\", "_") if file.filename else "overlay"
    filename = f"{file_id}_{safe_name}"
    file_path = overlay_dir / filename

    try:
        size_bytes = await stream_upload_to_disk(
            file, file_path, settings.upload_max_size_mb * 1024 * 1024
        )
    except UploadTooLargeError:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds {settings.upload_max_size_mb} MB limit",
        )
    await upload_in_thread(
        get_storage_backend(),
        file_path,
        storage_keys.project_overlay(project_id, filename),
    )

    # For video files, detect actual duration
    actual_duration = duration
    if media_type == "video":
        probed = await asyncio.to_thread(probe_duration, file_path)
        if probed:
            actual_duration = probed

    overlay = Overlay(
        project_id=project_id,
        user_id=user.id,
        overlay_type=overlay_type,
        media_type=media_type,
        filename=filename,
        original_name=file.filename or "overlay",
        duration=actual_duration,
        file_size_bytes=size_bytes,
    )
    db.add(overlay)
    await db.commit()
    await db.refresh(overlay)

    return {
        "id": overlay.id,
        "overlay_type": overlay.overlay_type,
        "media_type": overlay.media_type,
        "original_name": overlay.original_name,
        "duration": overlay.duration,
        "file_size_bytes": overlay.file_size_bytes,
        "created_at": overlay.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/overlays")
async def list_overlays(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_access_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(Overlay)
        .where(Overlay.project_id == project_id)
        .order_by(Overlay.created_at.desc())
    )
    overlays = result.scalars().all()

    return {
        "overlays": [
            {
                "id": o.id,
                "overlay_type": o.overlay_type,
                "media_type": o.media_type,
                "original_name": o.original_name,
                "duration": o.duration,
                "file_size_bytes": o.file_size_bytes,
                "created_at": o.created_at.isoformat(),
            }
            for o in overlays
        ]
    }


@router.delete("/overlays/{overlay_id}")
async def delete_overlay(
    overlay_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Overlay).where(Overlay.id == overlay_id))
    overlay = result.scalar_one_or_none()
    if not overlay:
        raise HTTPException(status_code=404, detail="Overlay not found")

    project = await can_write_project(db, overlay.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Overlay not found")

    file_path = settings.data_dir / "projects" / overlay.project_id / "overlays" / overlay.filename
    if file_path.exists():
        file_path.unlink()
    await delete_in_thread(
        get_storage_backend(),
        storage_keys.project_overlay(overlay.project_id, overlay.filename),
    )

    await db.delete(overlay)
    await db.commit()

    return {"ok": True}


@router.get("/overlays/{overlay_id}/file")
async def preview_overlay(
    overlay_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Overlay).where(Overlay.id == overlay_id))
    overlay = result.scalar_one_or_none()
    if not overlay:
        raise HTTPException(status_code=404, detail="Overlay not found")

    project = await can_access_project(db, overlay.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Overlay not found")

    overlay_key = storage_keys.project_overlay(overlay.project_id, overlay.filename)
    await release_session(db)
    streamed = await stream_in_thread(
        get_storage_backend(),
        overlay_key,
        request.headers.get("range"),
        request.headers.get("if-none-match"),
    )
    if streamed is not None:
        return streamed

    file_path = settings.data_dir / "projects" / overlay.project_id / "overlays" / overlay.filename
    response = http_cache.file_response(
        file_path, request.headers.get("if-none-match"), filename=overlay.original_name
    )
    if response is None:
        raise HTTPException(status_code=404, detail="File not found")
    return response
