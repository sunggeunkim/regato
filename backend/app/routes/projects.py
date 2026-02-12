from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import JobRecord, Project, User

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


@router.get("")
async def list_projects(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(Project).where(Project.user_id == user.id).order_by(Project.created_at.desc())
    )
    projects = result.scalars().all()

    project_ids = [p.id for p in projects]
    counts = {}
    if project_ids:
        count_result = await db.execute(
            select(JobRecord.project_id, func.count(JobRecord.id))
            .where(JobRecord.project_id.in_(project_ids))
            .group_by(JobRecord.project_id)
        )
        counts = dict(count_result.all())

    return {
        "projects": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "job_count": counts.get(p.id, 0),
                "created_at": p.created_at.isoformat(),
            }
            for p in projects
        ]
    }


@router.post("")
async def create_project(
    body: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = Project(user_id=user.id, name=body.name, description=body.description)
    db.add(project)
    await db.commit()
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "created_at": project.created_at.isoformat(),
    }


@router.get("/{project_id}")
async def get_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    job_count_result = await db.execute(
        select(func.count(JobRecord.id)).where(JobRecord.project_id == project_id)
    )
    job_count = job_count_result.scalar() or 0

    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "job_count": job_count,
        "created_at": project.created_at.isoformat(),
    }


@router.patch("/{project_id}")
async def update_project(
    project_id: str,
    body: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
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
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    await db.delete(project)
    await db.commit()
    return {"ok": True}
