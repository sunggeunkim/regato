"""The one home for the tenant visibility + access rules.

"Which Jobs / Projects / Clips can this user see, given their active tenant?"
and "may this user read/modify this resource?" are security-sensitive
invariants. Rather than re-derive them in every reader, each reader composes
the predicates and grant checks defined here.

Two families live here:

- **Query predicates** (``visible_jobs``, ``library_clips``, ``visible_projects``,
  ``visible_transcripts``)
  return SQLAlchemy boolean expressions to drop into a ``.where(...)``. They are
  pure — no I/O — so they can be unit-tested by executing them against seeded data.
- **Access grants** (``can_read_project``, ``can_write_project``, ``can_read_job``)
  are pure boolean decisions given an already-fetched tenant role. The async
  DB-fetching wrappers live in ``auth.py`` and delegate the decision here.
"""

import re

from sqlalchemy import false, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.db_models import JobRecord, Project, TranscriptRecord

# Tenant roles permitted to modify (write) tenant-scoped resources.
WRITE_ROLES = ("owner", "admin", "member")

# The scope shared by everyone, used for content anybody could fetch for
# themselves.
GLOBAL_SCOPE = "global"

# What may follow a scoped kind. Both tenant ids and user ids are UUIDs as this
# app mints them, and a scope becomes a directory, so anything outside this
# alphabet is either corrupt or an attempt to climb out of the directory it
# names.
_SCOPE_VALUE = re.compile(r"[A-Za-z0-9_-]{1,64}")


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
# Stored-transcript scopes
# --------------------------------------------------------------------------

def owner_scope(user_id: str, tenant_id: str | None) -> str:
    """The scope naming "whoever this job belongs to".

    A job inside a tenant's project belongs to that tenant, and every member of
    it can already see the job. A job outside one belongs to the person who
    made it and to nobody else. Those are the two visibility domains a job can
    have, so they are the two an entry filed on the job's behalf can have.
    """
    if tenant_id:
        return f"tenant:{tenant_id}"
    return f"user:{user_id}"


def transcript_scope(source_key: str, *, user_id: str, tenant_id: str | None) -> str:
    """Which scope a transcript of this video is filed under.

    **A YouTube video is filed globally.** It is public content: an entry says
    nothing the requester could not have fetched themselves, and sharing across
    tenants is where nearly all the reuse is - the same link submitted twice,
    by anybody, is the ordinary case.

    **An upload is filed under its owner.** Reusing one takes byte-identical
    files, so a hit means the requester already holds the content and learns
    nothing about it. What they would learn is that somebody *else* had it
    first, and that is a leak against near-zero benefit, since two people
    holding the same bytes is rare. Not a trade worth making.

    A key of neither kind is refused rather than filed somewhere plausible. It
    is a corrupted or hand-written value, and giving it a scope files a video
    under an identity nothing will look up again.
    """
    kind, _, _ = source_key.partition(":")
    if kind == "youtube":
        return GLOBAL_SCOPE
    if kind == "sha256":
        return owner_scope(user_id, tenant_id)
    raise ValueError(f"not a source key: {source_key!r}")


def visible_transcripts(user_id: str, tenant_id: str | None) -> ColumnElement[bool]:
    """Stored transcripts this requester may reuse.

    The global ones, plus the ones filed under whoever they are working as.
    Which of those a given video can actually match is decided by
    ``transcript_scope``; this says what the requester is allowed to see at all,
    so a mis-filed entry cannot be read across a tenant boundary.
    """
    return TranscriptRecord.scope.in_([GLOBAL_SCOPE, owner_scope(user_id, tenant_id)])


def scope_path(scope: str) -> str:
    """A scope as a path component: ``tenant:abc`` becomes ``tenant/abc``.

    Anything stored per scope has to turn one into somewhere to put it, and the
    translation is decided here, next to the scopes themselves, for the reason
    ``source_key_path`` is decided next to source keys: two independently
    invented layouts for one identity is how the same thing ends up filed under
    two names.

    The colon does not survive the trip - it is percent-encoded in URLs and is
    an illegal filename character on Windows and SMB shares. Only scopes this
    module mints may become paths, so a value carrying ``..`` or a slash raises
    rather than writing outside the directory it named.
    """
    if scope == GLOBAL_SCOPE:
        return GLOBAL_SCOPE
    kind, sep, value = scope.partition(":")
    if kind not in ("tenant", "user") or not sep or not _SCOPE_VALUE.fullmatch(value):
        raise ValueError(f"not a scope: {scope!r}")
    return f"{kind}/{value}"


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


# --------------------------------------------------------------------------
# Is the role worth fetching?
# --------------------------------------------------------------------------
#
# Each grant above takes a role the caller had to go and get, and getting it is
# two queries: the resource's project, and the caller's membership of that
# project's tenant. For most requests those two queries change nothing - a
# person looking at their own work is admitted by the first rule, whatever
# their role - and this is the hottest decision in the app, made before every
# clip download, every range request a video player makes and every cell in the
# scene picker's grid.
#
# So each grant has a companion saying whether its answer can still move. The
# companions are written in terms of the grant itself rather than by repeating
# its first rules, because a second copy of a visibility rule is exactly how the
# two end up disagreeing: asking the grant with no role gives precisely the
# answer ownership and admin decide, and a caller refused on that basis can only
# be admitted by the last rule, which needs a tenant to hang a role on.


def job_needs_tenant_role(job, user) -> bool:
    """Whether fetching ``user``'s tenant role can change ``can_read_job``."""
    return bool(job.project_id) and not can_read_job(job, user, None)


def project_needs_tenant_role(project, user, *, write: bool) -> bool:
    """Whether fetching ``user``'s tenant role can change the project grant."""
    grant = can_write_project if write else can_read_project
    return bool(project.tenant_id) and not grant(project, user, None)
