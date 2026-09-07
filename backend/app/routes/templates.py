import json

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import analysis_model, caption_language
from app.auth import can_access_project, can_write_project, require_approved
from app.database import get_db
from app.db_models import JobTemplate, User

router = APIRouter()


class TemplateCreate(BaseModel):
    name: str
    platforms: str = "instagram,youtube,tiktok"
    mode: str = "ai"
    caption_style: str | None = None
    audio_config: str | None = None
    overlay_config: str | None = None
    prompt_version_id: str | None = None
    min_clip_duration: int = 30
    max_clip_duration: int = 60
    analysis_model: str | None = None
    caption_language: str | None = None


class TemplateUpdate(BaseModel):
    name: str | None = None
    platforms: str | None = None
    mode: str | None = None
    caption_style: str | None = None
    audio_config: str | None = None
    overlay_config: str | None = None
    prompt_version_id: str | None = None
    min_clip_duration: int | None = None
    max_clip_duration: int | None = None
    analysis_model: str | None = None
    caption_language: str | None = None


def _template_to_dict(template: JobTemplate) -> dict:
    return {
        "id": template.id,
        "project_id": template.project_id,
        "name": template.name,
        "platforms": template.platforms.split(",") if template.platforms else [],
        "mode": template.mode,
        "caption_style": json.loads(template.caption_style) if template.caption_style else None,
        "audio_config": json.loads(template.audio_config) if template.audio_config else None,
        "overlay_config": json.loads(template.overlay_config) if template.overlay_config else None,
        "prompt_version_id": template.prompt_version_id,
        "min_clip_duration": template.min_clip_duration,
        "max_clip_duration": template.max_clip_duration,
        "analysis_model": template.analysis_model,
        "caption_language": template.caption_language,
        "created_at": template.created_at.isoformat(),
    }


@router.post("/projects/{project_id}/templates")
async def create_template(
    project_id: str,
    body: TemplateCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Validate mode
    if body.mode not in ("ai", "manual"):
        raise HTTPException(status_code=400, detail="mode must be 'ai' or 'manual'")

    # Validate platforms
    valid_platforms = {"instagram", "youtube", "tiktok"}
    platform_list = [p.strip() for p in body.platforms.split(",") if p.strip()]
    invalid = set(platform_list) - valid_platforms
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
    if not platform_list:
        raise HTTPException(status_code=400, detail="At least one platform is required")

    # Validate duration range
    if body.min_clip_duration >= body.max_clip_duration:
        raise HTTPException(
            status_code=400,
            detail="min_clip_duration must be less than max_clip_duration",
        )

    # Validate optional JSON fields
    if body.caption_style:
        try:
            json.loads(body.caption_style)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="caption_style must be valid JSON")
    if body.audio_config:
        try:
            json.loads(body.audio_config)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="audio_config must be valid JSON")
    if body.overlay_config:
        try:
            json.loads(body.overlay_config)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="overlay_config must be valid JSON")

    # Through the same rule job creation uses, so a template cannot hold a
    # model that fails on submit - the refusal would point at a choice made
    # weeks ago rather than anything the user just did.
    if body.analysis_model is not None:
        try:
            analysis_model.require_offerable(body.analysis_model)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    if body.caption_language is not None:
        try:
            caption_language.require_offerable(body.caption_language)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    template = JobTemplate(
        user_id=user.id,
        project_id=project_id,
        name=body.name,
        platforms=",".join(platform_list),
        mode=body.mode,
        caption_style=body.caption_style,
        audio_config=body.audio_config,
        overlay_config=body.overlay_config,
        prompt_version_id=body.prompt_version_id,
        min_clip_duration=body.min_clip_duration,
        max_clip_duration=body.max_clip_duration,
        analysis_model=body.analysis_model,
        caption_language=body.caption_language,
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)

    return _template_to_dict(template)


@router.get("/projects/{project_id}/templates")
async def list_templates(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_access_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(JobTemplate)
        .where(JobTemplate.project_id == project_id)
        .order_by(JobTemplate.created_at.desc())
    )
    templates = result.scalars().all()

    return {
        "templates": [_template_to_dict(t) for t in templates]
    }


@router.get("/templates/{template_id}")
async def get_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(JobTemplate).where(JobTemplate.id == template_id))
    template = result.scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    project = await can_access_project(db, template.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Template not found")

    return _template_to_dict(template)


@router.patch("/templates/{template_id}")
async def update_template(
    template_id: str,
    body: TemplateUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(JobTemplate).where(JobTemplate.id == template_id))
    template = result.scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    project = await can_write_project(db, template.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Template not found")

    if body.name is not None:
        template.name = body.name
    if body.platforms is not None:
        valid_platforms = {"instagram", "youtube", "tiktok"}
        platform_list = [p.strip() for p in body.platforms.split(",") if p.strip()]
        invalid = set(platform_list) - valid_platforms
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
        template.platforms = ",".join(platform_list)
    if body.mode is not None:
        if body.mode not in ("ai", "manual"):
            raise HTTPException(status_code=400, detail="mode must be 'ai' or 'manual'")
        template.mode = body.mode
    if body.caption_style is not None:
        try:
            json.loads(body.caption_style)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="caption_style must be valid JSON")
        template.caption_style = body.caption_style
    if body.audio_config is not None:
        try:
            json.loads(body.audio_config)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="audio_config must be valid JSON")
        template.audio_config = body.audio_config
    if body.overlay_config is not None:
        try:
            json.loads(body.overlay_config)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="overlay_config must be valid JSON")
        template.overlay_config = body.overlay_config
    if body.analysis_model is not None:
        try:
            analysis_model.require_offerable(body.analysis_model)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        template.analysis_model = body.analysis_model
    if body.caption_language is not None:
        try:
            caption_language.require_offerable(body.caption_language)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        template.caption_language = body.caption_language
    if body.prompt_version_id is not None:
        template.prompt_version_id = body.prompt_version_id
    if body.min_clip_duration is not None:
        template.min_clip_duration = body.min_clip_duration
    if body.max_clip_duration is not None:
        template.max_clip_duration = body.max_clip_duration

    # Re-validate duration range after updates
    if template.min_clip_duration >= template.max_clip_duration:
        raise HTTPException(
            status_code=400,
            detail="min_clip_duration must be less than max_clip_duration",
        )

    await db.commit()
    await db.refresh(template)

    return _template_to_dict(template)


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(JobTemplate).where(JobTemplate.id == template_id))
    template = result.scalar_one_or_none()
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")

    project = await can_write_project(db, template.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Template not found")

    await db.delete(template)
    await db.commit()

    return {"ok": True}
