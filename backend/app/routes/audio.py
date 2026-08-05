import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_project, can_write_project, require_approved
from app.config import settings
from app.database import get_db, release_session
from app.db_models import AudioTrack, User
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


@router.post("/projects/{project_id}/audio")
async def upload_audio(
    project_id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Save file
    audio_dir = settings.data_dir / "projects" / project_id / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    file_id = str(uuid.uuid4())
    safe_name = file.filename.replace("/", "_").replace("\\", "_") if file.filename else "audio"
    filename = f"{file_id}_{safe_name}"
    file_path = audio_dir / filename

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
        storage_keys.project_audio(project_id, filename),
    )

    duration = await asyncio.to_thread(probe_duration, file_path)

    track = AudioTrack(
        project_id=project_id,
        user_id=user.id,
        filename=filename,
        original_name=file.filename or "audio",
        duration=duration,
        file_size_bytes=size_bytes,
    )
    db.add(track)
    await db.commit()
    await db.refresh(track)

    return {
        "id": track.id,
        "original_name": track.original_name,
        "duration": track.duration,
        "file_size_bytes": track.file_size_bytes,
        "created_at": track.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/audio")
async def list_audio(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_access_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(AudioTrack)
        .where(AudioTrack.project_id == project_id)
        .order_by(AudioTrack.created_at.desc())
    )
    tracks = result.scalars().all()

    return {
        "tracks": [
            {
                "id": t.id,
                "original_name": t.original_name,
                "duration": t.duration,
                "file_size_bytes": t.file_size_bytes,
                "created_at": t.created_at.isoformat(),
            }
            for t in tracks
        ]
    }


@router.delete("/audio/{audio_id}")
async def delete_audio(
    audio_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(AudioTrack).where(AudioTrack.id == audio_id))
    track = result.scalar_one_or_none()
    if not track:
        raise HTTPException(status_code=404, detail="Audio track not found")

    project = await can_write_project(db, track.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Audio track not found")

    file_path = settings.data_dir / "projects" / track.project_id / "audio" / track.filename
    if file_path.exists():
        file_path.unlink()
    await delete_in_thread(
        get_storage_backend(),
        storage_keys.project_audio(track.project_id, track.filename),
    )

    await db.delete(track)
    await db.commit()

    return {"ok": True}


@router.get("/audio/{audio_id}/file")
async def preview_audio(
    audio_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(AudioTrack).where(AudioTrack.id == audio_id))
    track = result.scalar_one_or_none()
    if not track:
        raise HTTPException(status_code=404, detail="Audio track not found")

    project = await can_access_project(db, track.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Audio track not found")

    audio_key = storage_keys.project_audio(track.project_id, track.filename)
    await release_session(db)
    streamed = await stream_in_thread(
        get_storage_backend(),
        audio_key,
        request.headers.get("range"),
        request.headers.get("if-none-match"),
    )
    if streamed is not None:
        return streamed

    file_path = settings.data_dir / "projects" / track.project_id / "audio" / track.filename
    response = http_cache.file_response(
        file_path, request.headers.get("if-none-match"), filename=track.original_name
    )
    if response is None:
        raise HTTPException(status_code=404, detail="Audio file not found")
    return response
