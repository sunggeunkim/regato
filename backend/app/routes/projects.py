from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import JobRecord, Project, ProjectMember, User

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


class MemberInvite(BaseModel):
    email: str
    role: str = "viewer"


class MemberUpdate(BaseModel):
    role: str


@router.post("/{project_id}/members")
async def invite_member(
    project_id: str,
    body: MemberInvite,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    if body.role not in ("viewer", "editor", "admin"):
        raise HTTPException(status_code=400, detail="role must be viewer, editor, or admin")

    # Find user by email
    result = await db.execute(select(User).where(User.email == body.email))
    target_user = result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    # Check if already a member
    result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == target_user.id,
        )
    )
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="User is already a member")

    member = ProjectMember(
        project_id=project_id,
        user_id=target_user.id,
        role=body.role,
    )
    db.add(member)
    await db.commit()
    await db.refresh(member)

    return {
        "id": member.id,
        "project_id": member.project_id,
        "user_id": member.user_id,
        "email": target_user.email,
        "name": target_user.name,
        "role": member.role,
    }


@router.get("/{project_id}/members")
async def list_members(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(ProjectMember).where(ProjectMember.project_id == project_id)
    )
    members = result.scalars().all()

    member_list = []
    for m in members:
        user_result = await db.execute(select(User).where(User.id == m.user_id))
        u = user_result.scalar_one_or_none()
        member_list.append({
            "id": m.id,
            "user_id": m.user_id,
            "email": u.email if u else None,
            "name": u.name if u else None,
            "role": m.role,
            "invited_at": m.invited_at.isoformat(),
        })

    return {"members": member_list}


@router.patch("/{project_id}/members/{member_id}")
async def update_member(
    project_id: str,
    member_id: str,
    body: MemberUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.id == member_id, ProjectMember.project_id == project_id
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")

    if body.role not in ("viewer", "editor", "admin"):
        raise HTTPException(status_code=400, detail="role must be viewer, editor, or admin")

    member.role = body.role
    await db.commit()
    return {"ok": True}


@router.delete("/{project_id}/members/{member_id}")
async def remove_member(
    project_id: str,
    member_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")

    result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.id == member_id, ProjectMember.project_id == project_id
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")

    await db.delete(member)
    await db.commit()
    return {"ok": True}
