import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile, File
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_project, can_write_project, require_approved
from app.config import settings
from app.database import get_db, release_session
from app.db_models import User, Watermark
from app.services import http_cache, storage_keys
from app.services.storage import (
    delete_in_thread,
    get_storage_backend,
    stream_in_thread,
    upload_in_thread,
)
from app.services.upload_io import UploadTooLargeError, stream_upload_to_disk

router = APIRouter()

VALID_POSITIONS = {"top-left", "top-right", "bottom-left", "bottom-right"}


@router.post("/projects/{project_id}/watermark")
async def upload_watermark(
    project_id: str,
    position: str = Form(default="bottom-right"),
    opacity: float = Form(default=0.5),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Validate position
    if position not in VALID_POSITIONS:
        raise HTTPException(
            status_code=400,
            detail=f"position must be one of: {', '.join(sorted(VALID_POSITIONS))}",
        )

    # Validate opacity
    if not (0.0 <= opacity <= 1.0):
        raise HTTPException(status_code=400, detail="opacity must be between 0 and 1")

    # Save file
    watermark_dir = settings.data_dir / "projects" / project_id / "watermarks"
    watermark_dir.mkdir(parents=True, exist_ok=True)

    file_id = str(uuid.uuid4())
    safe_name = file.filename.replace("/", "_").replace("\\", "_") if file.filename else "watermark"
    filename = f"{file_id}_{safe_name}"
    file_path = watermark_dir / filename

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
        storage_keys.project_watermark(project_id, filename),
    )

    # Remove any existing watermark for this project
    result = await db.execute(
        select(Watermark).where(Watermark.project_id == project_id)
    )
    existing = result.scalar_one_or_none()
    if existing:
        old_path = settings.data_dir / "projects" / project_id / "watermarks" / existing.filename
        if old_path.exists():
            old_path.unlink()
        await delete_in_thread(
            get_storage_backend(),
            storage_keys.project_watermark(project_id, existing.filename),
        )
        await db.delete(existing)
        await db.flush()

    watermark = Watermark(
        project_id=project_id,
        user_id=user.id,
        filename=filename,
        original_name=file.filename or "watermark",
        position=position,
        opacity=opacity,
        file_size_bytes=size_bytes,
    )
    db.add(watermark)
    await db.commit()
    await db.refresh(watermark)

    return {
        "id": watermark.id,
        "project_id": watermark.project_id,
        "original_name": watermark.original_name,
        "position": watermark.position,
        "opacity": watermark.opacity,
        "file_size_bytes": watermark.file_size_bytes,
        "created_at": watermark.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/watermark")
async def get_watermark(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_access_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(Watermark).where(Watermark.project_id == project_id)
    )
    watermark = result.scalar_one_or_none()

    if not watermark:
        return {"watermark": None}

    return {
        "watermark": {
            "id": watermark.id,
            "project_id": watermark.project_id,
            "original_name": watermark.original_name,
            "position": watermark.position,
            "opacity": watermark.opacity,
            "file_size_bytes": watermark.file_size_bytes,
            "created_at": watermark.created_at.isoformat(),
        }
    }


@router.delete("/watermarks/{watermark_id}")
async def delete_watermark(
    watermark_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Watermark).where(Watermark.id == watermark_id))
    watermark = result.scalar_one_or_none()
    if not watermark:
        raise HTTPException(status_code=404, detail="Watermark not found")

    project = await can_write_project(db, watermark.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Watermark not found")

    file_path = settings.data_dir / "projects" / watermark.project_id / "watermarks" / watermark.filename
    if file_path.exists():
        file_path.unlink()
    await delete_in_thread(
        get_storage_backend(),
        storage_keys.project_watermark(watermark.project_id, watermark.filename),
    )

    await db.delete(watermark)
    await db.commit()

    return {"ok": True}


@router.get("/watermarks/{watermark_id}/file")
async def preview_watermark(
    watermark_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Watermark).where(Watermark.id == watermark_id))
    watermark = result.scalar_one_or_none()
    if not watermark:
        raise HTTPException(status_code=404, detail="Watermark not found")

    project = await can_access_project(db, watermark.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Watermark not found")

    watermark_key = storage_keys.project_watermark(watermark.project_id, watermark.filename)
    await release_session(db)
    streamed = await stream_in_thread(
        get_storage_backend(),
        watermark_key,
        request.headers.get("range"),
        request.headers.get("if-none-match"),
    )
    if streamed is not None:
        return streamed

    file_path = settings.data_dir / "projects" / watermark.project_id / "watermarks" / watermark.filename
    response = http_cache.file_response(
        file_path, request.headers.get("if-none-match"), filename=watermark.original_name
    )
    if response is None:
        raise HTTPException(status_code=404, detail="Watermark file not found")
    return response
