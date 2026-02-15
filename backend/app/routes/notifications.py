from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import Project, User, WebhookConfig

router = APIRouter()


class WebhookBody(BaseModel):
    url: str


@router.post("/projects/{project_id}/webhook")
async def set_webhook(
    project_id: str,
    body: WebhookBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Validate project ownership
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found")

    if not body.url or not body.url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="url must be a valid HTTP(S) URL")

    # Upsert: check if webhook already exists for this project
    result = await db.execute(
        select(WebhookConfig).where(WebhookConfig.project_id == project_id)
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.url = body.url
        webhook = existing
    else:
        webhook = WebhookConfig(
            user_id=user.id,
            project_id=project_id,
            url=body.url,
        )
        db.add(webhook)

    await db.commit()
    await db.refresh(webhook)

    return {
        "id": webhook.id,
        "project_id": webhook.project_id,
        "url": webhook.url,
        "created_at": webhook.created_at.isoformat(),
    }


@router.get("/projects/{project_id}/webhook")
async def get_webhook(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Validate project ownership
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(WebhookConfig).where(WebhookConfig.project_id == project_id)
    )
    webhook = result.scalar_one_or_none()

    if not webhook:
        return {"webhook": None}

    return {
        "webhook": {
            "id": webhook.id,
            "project_id": webhook.project_id,
            "url": webhook.url,
            "created_at": webhook.created_at.isoformat(),
        }
    }


@router.delete("/projects/{project_id}/webhook")
async def delete_webhook(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Validate project ownership
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user.id)
    )
    if not result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(WebhookConfig).where(WebhookConfig.project_id == project_id)
    )
    webhook = result.scalar_one_or_none()

    if not webhook:
        raise HTTPException(status_code=404, detail="Webhook not found")

    await db.delete(webhook)
    await db.commit()

    return {"ok": True}
