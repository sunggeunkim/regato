from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_project, can_write_project, require_admin, require_approved
from app.database import get_db
from app.db_models import PromptPreset, PromptVersion, User
from app.services.analyzer import DEFAULT_SYSTEM_PROMPT

router = APIRouter()


class PromptCreate(BaseModel):
    system_prompt: str
    user_prompt: str | None = Field(default=None, max_length=2000)
    min_clip_duration: int = Field(default=30, ge=5, le=300)
    max_clip_duration: int = Field(default=60, ge=10, le=600)


def _prompt_to_dict(pv: PromptVersion) -> dict:
    return {
        "id": pv.id,
        "project_id": pv.project_id,
        "version": pv.version,
        "system_prompt": pv.system_prompt,
        "user_prompt": pv.user_prompt,
        "min_clip_duration": pv.min_clip_duration,
        "max_clip_duration": pv.max_clip_duration,
        "created_at": pv.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/prompts")
async def list_prompt_versions(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    if not await can_access_project(db, project_id, user):
        raise HTTPException(status_code=404, detail="Project not found")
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
    if not await can_access_project(db, project_id, user):
        raise HTTPException(status_code=404, detail="Project not found")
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
            "user_prompt": None,
            "min_clip_duration": 30,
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
    if not await can_access_project(db, project_id, user):
        raise HTTPException(status_code=404, detail="Project not found")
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
    if not await can_write_project(db, project_id, user):
        raise HTTPException(status_code=404, detail="Project not found")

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
        user_prompt=body.user_prompt,
        min_clip_duration=body.min_clip_duration,
        max_clip_duration=body.max_clip_duration,
    )
    db.add(pv)
    await db.flush()

    return _prompt_to_dict(pv)


# --- Prompt Presets ---


class PresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str = ""
    user_prompt: str = Field(min_length=1, max_length=2000)


class PresetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    user_prompt: str | None = Field(default=None, min_length=1, max_length=2000)


def _preset_to_dict(p: PromptPreset) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "user_prompt": p.user_prompt,
        "is_global": p.is_global,
        "created_at": p.created_at.isoformat(),
    }


@router.get("/prompt-presets")
async def list_prompt_presets(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """List all prompt presets visible to the user (own + global)."""
    from sqlalchemy import or_

    result = await db.execute(
        select(PromptPreset)
        .where(
            or_(
                PromptPreset.user_id == user.id,
                PromptPreset.is_global == True,
            )
        )
        .order_by(PromptPreset.created_at.desc())
    )
    presets = result.scalars().all()
    return {"presets": [_preset_to_dict(p) for p in presets]}


@router.post("/prompt-presets")
async def create_prompt_preset(
    body: PresetCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Create a personal prompt preset."""
    preset = PromptPreset(
        user_id=user.id,
        name=body.name,
        description=body.description,
        user_prompt=body.user_prompt,
        is_global=False,
    )
    db.add(preset)
    await db.flush()
    return _preset_to_dict(preset)


@router.post("/prompt-presets/global")
async def create_global_prompt_preset(
    body: PresetCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
):
    """Create a global prompt preset (admin only)."""
    preset = PromptPreset(
        user_id=user.id,
        name=body.name,
        description=body.description,
        user_prompt=body.user_prompt,
        is_global=True,
    )
    db.add(preset)
    await db.flush()
    return _preset_to_dict(preset)


@router.get("/prompt-presets/{preset_id}")
async def get_prompt_preset(
    preset_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    from sqlalchemy import or_

    result = await db.execute(
        select(PromptPreset).where(
            PromptPreset.id == preset_id,
            or_(
                PromptPreset.user_id == user.id,
                PromptPreset.is_global == True,
            ),
        )
    )
    preset = result.scalar_one_or_none()
    if not preset:
        raise HTTPException(status_code=404, detail="Preset not found")
    return _preset_to_dict(preset)


@router.patch("/prompt-presets/{preset_id}")
async def update_prompt_preset(
    preset_id: str,
    body: PresetUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(PromptPreset).where(
            PromptPreset.id == preset_id,
            PromptPreset.user_id == user.id,
        )
    )
    preset = result.scalar_one_or_none()
    if not preset:
        raise HTTPException(status_code=404, detail="Preset not found")

    if body.name is not None:
        preset.name = body.name
    if body.description is not None:
        preset.description = body.description
    if body.user_prompt is not None:
        preset.user_prompt = body.user_prompt
    await db.flush()
    return _preset_to_dict(preset)


@router.delete("/prompt-presets/{preset_id}")
async def delete_prompt_preset(
    preset_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(PromptPreset).where(
            PromptPreset.id == preset_id,
            PromptPreset.user_id == user.id,
        )
    )
    preset = result.scalar_one_or_none()
    if not preset:
        raise HTTPException(status_code=404, detail="Preset not found")
    await db.delete(preset)
    return {"ok": True}
