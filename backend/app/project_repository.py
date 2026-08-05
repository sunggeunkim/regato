"""Project-aggregate persistence.

Functions flush; callers own the transaction boundary (``db.commit()``), matching
the convention in ``job_repository`` / ``clip_repository``. The visibility rule is
delegated to the tenant-scope seam.
"""

from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import tenant_scope
from app.db_models import (
    AudioTrack,
    JobRecord,
    Overlay,
    Project,
    PromptVersion,
    TenantMembership,
)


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


#: The tables whose rows belong to a project and go when it does.
_PROJECT_OWNED = (PromptVersion, AudioTrack, Overlay)


async def delete_project(db: AsyncSession, project_id: str) -> None:
    """Remove a project and the assets filed under it, without reading any of it.

    A project's jobs survive it: a deleted project releases its jobs rather than
    taking them with it, so the two columns naming it are nulled. Its prompt
    versions, audio tracks and overlays go with it.

    Six statements, whatever the project holds. Handing the project object to
    the session instead made the whole of it the price of removing it: the three
    owned collections carry ``delete-orphan``, so each was fetched and then
    deleted a row at a time, and ``Project.jobs`` carries no cascade, so every
    job of the project was fetched *whole* - ``scene_data`` and all - purely to
    have its ``project_id`` set to null one ``UPDATE`` per row. The jobs were
    then fetched a second time over, once per prompt version, to null
    ``prompt_version_id`` the same way. Measured on a project of 20 jobs of 400
    scenes, 5 prompt versions, 3 audio tracks and 2 overlays on real
    PostgreSQL 16: 14 round trips over 40 parameter sets and 20.9 ms against 6
    and 7.7 ms, with 3.6 MB of scene data (89,949 bytes a job, read twice over)
    no longer fetched to be dropped.

    The rows are removed here rather than left to the database's own
    ``ON DELETE CASCADE`` and ``ON DELETE SET NULL`` for the reason
    ``job_repository.delete_job`` states: SQLite enforces no foreign key unless
    it is asked to, and the test suite runs on SQLite. What this app has never
    removed itself - a project's watermarks, templates and webhook config - is
    still the database's to cascade.

    ``synchronize_session=False`` is safe because no caller reads any of these
    rows afterwards; the project row itself is deleted by id for the same
    reason. The one ordering that matters is that a job stops naming a prompt
    version before that version is removed.
    """
    owned_versions = select(PromptVersion.id).where(PromptVersion.project_id == project_id)
    await db.execute(
        update(JobRecord)
        .where(JobRecord.prompt_version_id.in_(owned_versions))
        .values(prompt_version_id=None)
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        update(JobRecord)
        .where(JobRecord.project_id == project_id)
        .values(project_id=None)
        .execution_options(synchronize_session=False)
    )
    for model in _PROJECT_OWNED:
        await db.execute(
            delete(model)
            .where(model.project_id == project_id)
            .execution_options(synchronize_session=False)
        )
    await db.execute(
        delete(Project)
        .where(Project.id == project_id)
        .execution_options(synchronize_session=False)
    )
    await db.flush()
