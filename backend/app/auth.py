import secrets
from datetime import datetime, timedelta, timezone

from authlib.integrations.starlette_client import OAuth
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.db_models import JobRecord, Project, Session, Tenant, TenantMembership, User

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
    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(
        select(Session).where(
            Session.id == session_id,
            Session.expires_at > datetime.now(timezone.utc),
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=401, detail="Session expired")

    result = await db.execute(select(User).where(User.id == session.user_id))
    user = result.scalar_one_or_none()
    if not user:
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
    if project.user_id == user.id:
        return project
    if user.role == "admin":
        return project
    if project.tenant_id:
        role = await get_tenant_role(db, project.tenant_id, user.id)
        if role is not None:
            return project
    return None


async def can_write_project(db: AsyncSession, project_id: str, user: User) -> Project | None:
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        return None
    if project.user_id == user.id:
        return project
    if user.role == "admin":
        return project
    if project.tenant_id:
        role = await get_tenant_role(db, project.tenant_id, user.id)
        if role in ("owner", "admin", "member"):
            return project
    return None


async def can_access_job(db: AsyncSession, job: JobRecord, user: User) -> bool:
    if job.user_id == user.id:
        return True
    if user.role == "admin":
        return True
    # If job is in a tenant project, all tenant members can access it
    if job.project_id:
        project = await db.get(Project, job.project_id)
        if project and project.tenant_id:
            role = await get_tenant_role(db, project.tenant_id, user.id)
            if role is not None:
                return True
    return False
