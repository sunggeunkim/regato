from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import tenant_scope
from app.auth import can_access_project, can_write_project, require_approved
from app.database import get_db
from app.db_models import JobRecord, Project, TenantMembership, User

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
    # Tenants the user belongs to, fed to the shared tenant-scope seam which owns
    # the personal / by-tenant / scope=all visibility rule.
    member_ids_result = await db.execute(
        select(TenantMembership.tenant_id).where(TenantMembership.user_id == user.id)
    )
    member_tenant_ids = list(member_ids_result.scalars().all())

    visibility = tenant_scope.visible_projects(
        user.id,
        is_admin=user.role == "admin",
        scope=scope,
        tenant_id=tenant_id,
        member_tenant_ids=member_tenant_ids,
    )
    query = select(Project).where(visibility)

    result = await db.execute(query.order_by(Project.created_at.desc()))
    projects = result.scalars().all()

    project_ids = [p.id for p in projects]
    counts = {}
    last_activities = {}
    if project_ids:
        stats_result = await db.execute(
            select(
                JobRecord.project_id,
                func.count(JobRecord.id),
                func.max(JobRecord.created_at),
            )
            .where(JobRecord.project_id.in_(project_ids))
            .group_by(JobRecord.project_id)
        )
        for pid, cnt, last_at in stats_result.all():
            counts[pid] = cnt
            last_activities[pid] = last_at

    return {
        "projects": [
            _project_dict(p, counts.get(p.id, 0), last_activities.get(p.id))
            for p in projects
        ]
    }


@router.post("")
async def create_project(
    body: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project = Project(
        user_id=user.id,
        name=body.name,
        description=body.description,
        tenant_id=user.active_tenant_id,
    )
    db.add(project)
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

    job_count_result = await db.execute(
        select(func.count(JobRecord.id)).where(JobRecord.project_id == project_id)
    )
    job_count = job_count_result.scalar() or 0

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

    await db.delete(project)
    await db.commit()
    return {"ok": True}
