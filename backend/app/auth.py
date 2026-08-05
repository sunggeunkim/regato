import secrets
from datetime import datetime, timedelta, timezone

from authlib.integrations.starlette_client import OAuth
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import tenant_scope
from app.config import settings
from app.database import get_db
from app.db_models import JobRecord, Project, Session, TenantMembership, User

oauth = OAuth()
oauth.register(
    name="google",
    client_id=settings.google_client_id,
    client_secret=settings.google_client_secret,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

SESSION_COOKIE = "session_id"


async def create_session(user_id: str, db: AsyncSession) -> str:
    token = secrets.token_urlsafe(64)
    session = Session(
        id=token,
        user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.session_max_age_days),
    )
    db.add(session)
    await db.flush()
    return token


async def delete_session(session_id: str, db: AsyncSession):
    result = await db.execute(select(Session).where(Session.id == session_id))
    session = result.scalar_one_or_none()
    if session:
        await db.delete(session)
        await db.flush()


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> User:
    """Who is making this request, in one statement.

    This is the most-executed query in the app: every authenticated endpoint
    depends on it, so it runs before any handler does its own work - once per
    clip download, once per range request a video player makes, once per cell
    in the scene picker's grid. It used to be two statements, a session lookup
    and then a user lookup on the id that session carried, which is two round
    trips to answer one question. The session's whole reason to exist is to
    name a user, so the join belongs in the database.

    The join is outer rather than inner so the two failures stay
    distinguishable: no row at all means there is no live session under that
    cookie, while a row with no user means the session outlived the account it
    names. Only the session's id is selected beside the user, because nothing
    here reads the rest of the session row.
    """
    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(
        select(Session.id, User)
        .select_from(Session)
        .outerjoin(User, User.id == Session.user_id)
        .where(
            Session.id == session_id,
            Session.expires_at > datetime.now(timezone.utc),
        )
    )
    row = result.first()
    if row is None:
        raise HTTPException(status_code=401, detail="Session expired")

    user = row[1]
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")

    return user


async def require_approved(user: User = Depends(get_current_user)) -> User:
    if user.role == "pending":
        raise HTTPException(status_code=403, detail="pending_approval")
    if user.role not in ("approved", "admin"):
        raise HTTPException(status_code=403, detail="Access denied")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


async def get_tenant_role(db: AsyncSession, tenant_id: str, user_id: str) -> str | None:
    result = await db.execute(
        select(TenantMembership.role).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def can_access_project(db: AsyncSession, project_id: str, user: User) -> Project | None:
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return None
    role = await get_tenant_role(db, project.tenant_id, user.id) if project.tenant_id else None
    return project if tenant_scope.can_read_project(project, user, role) else None


async def can_write_project(db: AsyncSession, project_id: str, user: User) -> Project | None:
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return None
    role = await get_tenant_role(db, project.tenant_id, user.id) if project.tenant_id else None
    return project if tenant_scope.can_write_project(project, user, role) else None


async def can_access_job(db: AsyncSession, job: JobRecord, user: User) -> bool:
    # Resolve the user's role in the job's project's tenant (if any), then defer
    # the grant decision to the shared tenant-scope seam.
    role = None
    if job.project_id:
        project = await db.get(Project, job.project_id)
        role = await get_tenant_role(db, project.tenant_id, user.id) if project and project.tenant_id else None
    return tenant_scope.can_read_job(job, user, role)
