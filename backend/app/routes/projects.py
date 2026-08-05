from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import project_repository
from app.auth import can_access_project, can_write_project, require_approved
from app.database import get_db
from app.db_models import User

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


def _project_dict(p, job_count=0, last_activity=None):
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "tenant_id": p.tenant_id,
        "job_count": job_count,
        "last_activity": last_activity.isoformat() if last_activity else None,
        "created_at": p.created_at.isoformat(),
    }


@router.get("")
async def list_projects(
    tenant_id: str | None = None,
    scope: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    rows = await project_repository.list_visible_with_stats(
        db,
        user_id=user.id,
        is_admin=user.role == "admin",
        scope=scope,
        tenant_id=tenant_id,
    )
    return {
        "projects": [
            _project_dict(p, job_count, last_activity)
            for p, job_count, last_activity in rows
        ]
    }


@router.post("")
async def create_project(
    body: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await project_repository.create_project(
        db,
        user_id=user.id,
        name=body.name,
        description=body.description,
        tenant_id=user.active_tenant_id,
    )
    await db.commit()
    return _project_dict(project)


@router.get("/{project_id}")
async def get_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_access_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    job_count = await project_repository.job_count(db, project_id)
    return _project_dict(project, job_count)


@router.patch("/{project_id}")
async def update_project(
    project_id: str,
    body: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if body.name is not None:
        project.name = body.name
    if body.description is not None:
        project.description = body.description

    await db.commit()
    return {"ok": True}


@router.delete("/{project_id}")
async def delete_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = await can_write_project(db, project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    await project_repository.delete_project(db, project.id)
    # The row is gone, so the object the access check loaded must not stay in
    # the session's identity map claiming otherwise.
    db.expunge(project)
    await db.commit()
    return {"ok": True}
