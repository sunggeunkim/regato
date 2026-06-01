"""Project-aggregate persistence.

Functions flush; callers own the transaction boundary (``db.commit()``), matching
the convention in ``job_repository`` / ``clip_repository``. The visibility rule is
delegated to the tenant-scope seam.
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import tenant_scope
from app.db_models import JobRecord, Project, TenantMembership


async def _member_tenant_ids(db: AsyncSession, user_id: str) -> list[str]:
    result = await db.execute(
        select(TenantMembership.tenant_id).where(TenantMembership.user_id == user_id)
    )
    return list(result.scalars().all())


async def list_visible_with_stats(
    db: AsyncSession,
    *,
    user_id: str,
    is_admin: bool,
    scope: str | None,
    tenant_id: str | None,
) -> list[tuple[Project, int, datetime | None]]:
    """Projects visible to the user (per the tenant-scope seam) with per-project
    job count and last-activity timestamp. Ordered newest-first."""
    visibility = tenant_scope.visible_projects(
        user_id,
        is_admin=is_admin,
        scope=scope,
        tenant_id=tenant_id,
        member_tenant_ids=await _member_tenant_ids(db, user_id),
    )
    result = await db.execute(
        select(Project).where(visibility).order_by(Project.created_at.desc())
    )
    projects = list(result.scalars().all())

    counts: dict[str, int] = {}
    last_activities: dict[str, datetime] = {}
    project_ids = [p.id for p in projects]
    if project_ids:
        stats = await db.execute(
            select(
                JobRecord.project_id,
                func.count(JobRecord.id),
                func.max(JobRecord.created_at),
            )
            .where(JobRecord.project_id.in_(project_ids))
            .group_by(JobRecord.project_id)
        )
        for pid, cnt, last_at in stats.all():
            counts[pid] = cnt
            last_activities[pid] = last_at

    return [(p, counts.get(p.id, 0), last_activities.get(p.id)) for p in projects]


async def create_project(
    db: AsyncSession,
    *,
    user_id: str,
    name: str,
    description: str,
    tenant_id: str | None,
) -> Project:
    project = Project(user_id=user_id, name=name, description=description, tenant_id=tenant_id)
    db.add(project)
    await db.flush()
    return project


async def job_count(db: AsyncSession, project_id: str) -> int:
    result = await db.execute(
        select(func.count(JobRecord.id)).where(JobRecord.project_id == project_id)
    )
    return result.scalar() or 0


async def delete_project(db: AsyncSession, project: Project) -> None:
    await db.delete(project)
    await db.flush()
