"""The one home for the tenant visibility + access rules.

"Which Jobs / Projects / Clips can this user see, given their active tenant?"
and "may this user read/modify this resource?" are security-sensitive
invariants. Rather than re-derive them in every reader, each reader composes
the predicates and grant checks defined here.

Two families live here:

- **Query predicates** (``visible_jobs``, ``library_clips``, ``visible_projects``)
  return SQLAlchemy boolean expressions to drop into a ``.where(...)``. They are
  pure — no I/O — so they can be unit-tested by executing them against seeded data.
- **Access grants** (``can_read_project``, ``can_write_project``, ``can_read_job``)
  are pure boolean decisions given an already-fetched tenant role. The async
  DB-fetching wrappers live in ``auth.py`` and delegate the decision here.
"""

from sqlalchemy import false, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.db_models import JobRecord, Project

# Tenant roles permitted to modify (write) tenant-scoped resources.
WRITE_ROLES = ("owner", "admin", "member")


# --------------------------------------------------------------------------
# Query visibility predicates
# --------------------------------------------------------------------------

def visible_jobs(user_id: str, active_tenant_id: str | None) -> ColumnElement[bool]:
    """Jobs the user may list, given their active tenant context.

    Tenant context: every job in the active tenant's projects (shared across all
    members). Personal context: the user's own jobs that either have no project
    or live in a personal (tenant-less) project.
    """
    if active_tenant_id:
        tenant_project_ids = select(Project.id).where(Project.tenant_id == active_tenant_id)
        return JobRecord.project_id.in_(tenant_project_ids)

    personal_project_ids = select(Project.id).where(
        Project.user_id == user_id, Project.tenant_id.is_(None)
    )
    return (JobRecord.user_id == user_id) & (
        JobRecord.project_id.is_(None) | JobRecord.project_id.in_(personal_project_ids)
    )


def library_clips(user_id: str, active_tenant_id: str | None) -> ColumnElement[bool]:
    """Jobs whose clips appear in a user's clip library.

    Always the user's own jobs; in a tenant context, also jobs explicitly shared
    with that tenant. Applies to a query joined from ``ClipRecord`` to ``JobRecord``.
    """
    conditions = [JobRecord.user_id == user_id]
    if active_tenant_id:
        tenant_project_ids = select(Project.id).where(Project.tenant_id == active_tenant_id)
        conditions.append(
            JobRecord.shared_with_tenant.is_(True)
            & JobRecord.project_id.in_(tenant_project_ids)
        )
    return or_(*conditions)


def visible_projects(
    user_id: str,
    *,
    is_admin: bool,
    scope: str | None,
    tenant_id: str | None,
    member_tenant_ids: list[str],
) -> ColumnElement[bool]:
    """Projects the user may list.

    - ``scope == "all"``: personal projects plus every project in a tenant the
      user belongs to.
    - explicit ``tenant_id``: that tenant's projects, but only if the user is a
      member (or admin); otherwise nothing.
    - default (personal): the user's own tenant-less projects.
    """
    if scope == "all":
        conditions = [Project.user_id == user_id]
        if member_tenant_ids:
            conditions.append(Project.tenant_id.in_(member_tenant_ids))
        return or_(*conditions)

    if tenant_id:
        if is_admin or tenant_id in member_tenant_ids:
            return Project.tenant_id == tenant_id
        return false()

    return (Project.user_id == user_id) & Project.tenant_id.is_(None)


# --------------------------------------------------------------------------
# Access grants (pure decisions; role is fetched by the caller)
# --------------------------------------------------------------------------

def can_read_project(project, user, tenant_role: str | None) -> bool:
    """Whether ``user`` may read ``project`` given their role in the project's tenant."""
    if project.user_id == user.id:
        return True
    if user.role == "admin":
        return True
    if project.tenant_id and tenant_role is not None:
        return True
    return False


def can_write_project(project, user, tenant_role: str | None) -> bool:
    """Whether ``user`` may modify ``project`` given their role in the project's tenant."""
    if project.user_id == user.id:
        return True
    if user.role == "admin":
        return True
    if project.tenant_id and tenant_role in WRITE_ROLES:
        return True
    return False


def can_read_job(job, user, tenant_role: str | None) -> bool:
    """Whether ``user`` may read ``job`` given their role in the job's project's tenant.

    ``tenant_role`` should be ``None`` when the job has no tenant-scoped project.
    """
    if job.user_id == user.id:
        return True
    if user.role == "admin":
        return True
    if job.project_id and tenant_role is not None:
        return True
    return False
