from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import Tag, User
from app.job_repository import add_tag_to_job, get_job_access, remove_tag_from_job

router = APIRouter(tags=["tags"])


class TagCreate(BaseModel):
    name: str
    color: str = "#3b82f6"


class TagUpdate(BaseModel):
    name: str | None = None
    color: str | None = None


class TagAssign(BaseModel):
    tag_id: str


@router.get("/tags")
async def list_tags(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(Tag).where(Tag.user_id == user.id).order_by(Tag.name)
    )
    tags = result.scalars().all()
    return {
        "tags": [
            {"id": t.id, "name": t.name, "color": t.color}
            for t in tags
        ]
    }


@router.post("/tags")
async def create_tag(
    body: TagCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    tag = Tag(user_id=user.id, name=body.name, color=body.color)
    db.add(tag)
    await db.commit()
    return {"id": tag.id, "name": tag.name, "color": tag.color}


@router.patch("/tags/{tag_id}")
async def update_tag(
    tag_id: str,
    body: TagUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Tag).where(Tag.id == tag_id))
    tag = result.scalar_one_or_none()
    if not tag or tag.user_id != user.id:
        raise HTTPException(status_code=404, detail="Tag not found")

    if body.name is not None:
        tag.name = body.name
    if body.color is not None:
        tag.color = body.color

    await db.commit()
    return {"ok": True}


@router.delete("/tags/{tag_id}")
async def delete_tag(
    tag_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Tag).where(Tag.id == tag_id))
    tag = result.scalar_one_or_none()
    if not tag or tag.user_id != user.id:
        raise HTTPException(status_code=404, detail="Tag not found")

    await db.delete(tag)
    await db.commit()
    return {"ok": True}


@router.post("/jobs/{job_id}/tags")
async def assign_tag_to_job(
    job_id: str,
    body: TagAssign,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job_access(db, job_id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Job not found")

    result = await db.execute(select(Tag).where(Tag.id == body.tag_id))
    tag = result.scalar_one_or_none()
    if not tag or tag.user_id != user.id:
        raise HTTPException(status_code=404, detail="Tag not found")

    await add_tag_to_job(db, job_id, body.tag_id)
    await db.commit()
    return {"ok": True}


@router.delete("/jobs/{job_id}/tags/{tag_id}")
async def unassign_tag_from_job(
    job_id: str,
    tag_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job_access(db, job_id)
    if not job or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Job not found")

    await remove_tag_from_job(db, job_id, tag_id)
    await db.commit()
    return {"ok": True}
