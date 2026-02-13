from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import Project, PromptVersion, User
from app.services.analyzer import DEFAULT_SYSTEM_PROMPT

router = APIRouter()


class PromptCreate(BaseModel):
    system_prompt: str
    min_clip_duration: int = Field(default=15, ge=5, le=300)
    max_clip_duration: int = Field(default=60, ge=10, le=600)


def _prompt_to_dict(pv: PromptVersion) -> dict:
    return {
        "id": pv.id,
        "project_id": pv.project_id,
        "version": pv.version,
        "system_prompt": pv.system_prompt,
        "min_clip_duration": pv.min_clip_duration,
        "max_clip_duration": pv.max_clip_duration,
        "created_at": pv.created_at.isoformat(),
    }


async def _validate_project_access(
    db: AsyncSession, project_id: str, user: User
) -> Project:
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/projects/{project_id}/prompts")
async def list_prompt_versions(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    await _validate_project_access(db, project_id, user)
    result = await db.execute(
        select(PromptVersion)
        .where(PromptVersion.project_id == project_id)
        .order_by(PromptVersion.version.desc())
    )
    versions = result.scalars().all()
    return {"prompts": [_prompt_to_dict(pv) for pv in versions]}


@router.get("/projects/{project_id}/prompts/latest")
async def get_latest_prompt(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    await _validate_project_access(db, project_id, user)
    result = await db.execute(
        select(PromptVersion)
        .where(PromptVersion.project_id == project_id)
        .order_by(PromptVersion.version.desc())
        .limit(1)
    )
    pv = result.scalar_one_or_none()
    if not pv:
        return {
            "id": None,
            "project_id": project_id,
            "version": 0,
            "system_prompt": DEFAULT_SYSTEM_PROMPT,
            "min_clip_duration": 15,
            "max_clip_duration": 60,
            "created_at": None,
        }
    return _prompt_to_dict(pv)


@router.get("/projects/{project_id}/prompts/{version}")
async def get_prompt_version(
    project_id: str,
    version: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    await _validate_project_access(db, project_id, user)
    result = await db.execute(
        select(PromptVersion).where(
            PromptVersion.project_id == project_id,
            PromptVersion.version == version,
        )
    )
    pv = result.scalar_one_or_none()
    if not pv:
        raise HTTPException(status_code=404, detail="Prompt version not found")
    return _prompt_to_dict(pv)


@router.post("/projects/{project_id}/prompts")
async def create_prompt_version(
    project_id: str,
    body: PromptCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    await _validate_project_access(db, project_id, user)

    if body.min_clip_duration >= body.max_clip_duration:
        raise HTTPException(
            status_code=400,
            detail="min_clip_duration must be less than max_clip_duration",
        )

    result = await db.execute(
        select(func.coalesce(func.max(PromptVersion.version), 0)).where(
            PromptVersion.project_id == project_id
        )
    )
    current_max = result.scalar()
    next_version = current_max + 1

    pv = PromptVersion(
        project_id=project_id,
        user_id=user.id,
        version=next_version,
        system_prompt=body.system_prompt,
        min_clip_duration=body.min_clip_duration,
        max_clip_duration=body.max_clip_duration,
    )
    db.add(pv)
    await db.flush()

    return _prompt_to_dict(pv)
