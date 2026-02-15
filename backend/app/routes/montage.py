import asyncio
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.config import settings
from app.database import AsyncSessionLocal, get_db
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Montage, User

router = APIRouter()

VALID_TRANSITIONS = {"cut", "fade", "dissolve"}


class MontageCreate(BaseModel):
    clip_ids: list[str]
    transition: str = "cut"


async def _run_montage_task(montage_id: str):
    """Background task that builds a montage from clips."""
    from app.services.montage_service import create_montage
    from app.worker import run_in_thread

    async with AsyncSessionLocal() as db:
        try:
            result = await db.execute(
                select(Montage).where(Montage.id == montage_id)
            )
            montage = result.scalar_one_or_none()
            if not montage:
                return

            clip_ids = json.loads(montage.clip_ids)

            # Resolve clip file paths (use the first export of each clip)
            clip_paths: list[Path] = []
            for cid in clip_ids:
                result = await db.execute(
                    select(ClipRecord).where(ClipRecord.id == cid)
                )
                clip = result.scalar_one_or_none()
                if not clip:
                    raise ValueError(f"Clip {cid} not found")

                result = await db.execute(
                    select(ClipExportRecord)
                    .where(ClipExportRecord.clip_id == cid)
                    .limit(1)
                )
                export = result.scalar_one_or_none()
                if not export:
                    raise ValueError(f"No exports found for clip {cid}")

                clip_path = settings.data_dir / "jobs" / clip.job_id / "clips" / export.filename
                if not clip_path.exists():
                    raise ValueError(f"Clip file not found: {clip_path}")
                clip_paths.append(clip_path)

            # Build output path
            montage_dir = settings.data_dir / "montages"
            montage_dir.mkdir(parents=True, exist_ok=True)
            output_filename = f"{montage_id}.mp4"
            output_path = montage_dir / output_filename

            # Run ffmpeg montage in thread pool
            await run_in_thread(
                create_montage, clip_paths, output_path, montage.transition
            )

            montage.status = "complete"
            montage.output_filename = output_filename
            await db.commit()

        except Exception as exc:
            montage.status = "failed"
            montage.error = str(exc)
            await db.commit()


@router.post("/montage")
async def create_montage_endpoint(
    body: MontageCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    if not body.clip_ids:
        raise HTTPException(status_code=400, detail="clip_ids must not be empty")

    if body.transition not in VALID_TRANSITIONS:
        raise HTTPException(
            status_code=400,
            detail=f"transition must be one of: {', '.join(sorted(VALID_TRANSITIONS))}",
        )

    # Verify all clips exist and belong to user
    result = await db.execute(
        select(ClipRecord).where(ClipRecord.id.in_(body.clip_ids))
    )
    clips = result.scalars().all()
    found_ids = {c.id for c in clips}
    missing = set(body.clip_ids) - found_ids
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Clips not found: {', '.join(missing)}",
        )

    # Verify ownership via jobs
    job_ids = {c.job_id for c in clips}
    result = await db.execute(
        select(JobRecord).where(JobRecord.id.in_(job_ids))
    )
    jobs = result.scalars().all()
    for job in jobs:
        if job.user_id != user.id and user.role != "admin":
            raise HTTPException(status_code=403, detail="Access denied to one or more clips")

    montage = Montage(
        user_id=user.id,
        clip_ids=json.dumps(body.clip_ids),
        transition=body.transition,
        status="pending",
    )
    db.add(montage)
    await db.commit()
    await db.refresh(montage)

    # Launch montage task in background
    asyncio.create_task(_run_montage_task(montage.id))

    return {
        "id": montage.id,
        "status": montage.status,
        "clip_ids": body.clip_ids,
        "transition": montage.transition,
        "created_at": montage.created_at.isoformat(),
    }


@router.get("/montage/{montage_id}")
async def get_montage(
    montage_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(Montage).where(
            Montage.id == montage_id, Montage.user_id == user.id
        )
    )
    montage = result.scalar_one_or_none()
    if not montage:
        raise HTTPException(status_code=404, detail="Montage not found")

    response = {
        "id": montage.id,
        "status": montage.status,
        "clip_ids": json.loads(montage.clip_ids),
        "transition": montage.transition,
        "output_filename": montage.output_filename,
        "error": montage.error,
        "created_at": montage.created_at.isoformat(),
    }

    if montage.output_filename and montage.status == "complete":
        response["download_url"] = f"/api/montage/{montage.id}/download"

    return response
