from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone
from authlib.integrations.base_client.errors import MismatchingStateError

from app.auth import (
    SESSION_COOKIE,
    create_session,
    delete_session,
    get_current_user,
    oauth,
)
from app.config import settings
from app.database import get_db
from app.db_models import Tenant, TenantMembership, User, JobRecord, ClipRecord

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/login")
async def login(request: Request):
    # Build redirect_uri dynamically based on the request origin
    # This allows OAuth to work with localhost, ngrok, and other domains
    origin = request.headers.get("origin") or request.headers.get("referer", "").rstrip("/")
    if not origin:
        # Fallback to localhost for direct API access
        origin = "http://localhost:5173"
    else:
        # Remove trailing path from referer if present
        origin = origin.split("/")[0] + "//" + origin.split("//")[1].split("/")[0]

    redirect_uri = f"{origin}/api/auth/callback"
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.get("/callback", name="auth_callback")
async def auth_callback(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        token = await oauth.google.authorize_access_token(request)
    except MismatchingStateError:
        return RedirectResponse(url="/login?error=auth_failed")
    userinfo = token.get("userinfo")
    if not userinfo:
        return JSONResponse({"error": "Failed to get user info"}, status_code=400)

    google_id = userinfo["sub"]
    email = userinfo["email"]
    name = userinfo.get("name", email)
    picture = userinfo.get("picture")

    # Check if user exists by google_id
    result = await db.execute(select(User).where(User.google_id == google_id))
    user = result.scalar_one_or_none()

    if not user:
        # Check if a seeded placeholder exists for this email
        result = await db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()
        if user and user.google_id == "__seed_placeholder__":
            user.google_id = google_id
            user.name = name
            user.picture_url = picture
        elif user:
            # Email exists with different google_id — update
            user.google_id = google_id
            user.name = name
            user.picture_url = picture
        else:
            # New user
            user = User(
                email=email,
                name=name,
                picture_url=picture,
                google_id=google_id,
                role="pending",
            )
            db.add(user)
            await db.flush()

    session_token = await create_session(user.id, db)
    await db.commit()

    response = RedirectResponse(url="/")
    response.set_cookie(
        key=SESSION_COOKIE,
        value=session_token,
        max_age=settings.session_max_age_days * 86400,
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    session_id = request.cookies.get(SESSION_COOKIE)
    if session_id:
        await delete_session(session_id, db)
        await db.commit()

    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/me")
async def me(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Fetch tenant memberships
    result = await db.execute(
        select(TenantMembership, Tenant)
        .join(Tenant, TenantMembership.tenant_id == Tenant.id)
        .where(TenantMembership.user_id == user.id)
    )
    memberships = result.all()

    tenants = [
        {"id": t.id, "name": t.name, "role": m.role}
        for m, t in memberships
    ]

    active_tenant = None
    if user.active_tenant_id:
        for item in tenants:
            if item["id"] == user.active_tenant_id:
                active_tenant = {"id": item["id"], "name": item["name"]}
                break

    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "picture_url": user.picture_url,
        "role": user.role,
        "active_tenant_id": user.active_tenant_id,
        "active_tenant": active_tenant,
        "tenants": tenants,
    }


@router.get("/stats")
async def get_user_stats(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get user statistics including jobs and clips counts."""
    # Total jobs count
    total_jobs_result = await db.execute(
        select(func.count(JobRecord.id)).where(JobRecord.user_id == user.id)
    )
    total_jobs = total_jobs_result.scalar() or 0

    # Jobs this month
    now = datetime.now(timezone.utc)
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    jobs_this_month_result = await db.execute(
        select(func.count(JobRecord.id))
        .where(JobRecord.user_id == user.id)
        .where(JobRecord.created_at >= month_start)
    )
    jobs_this_month = jobs_this_month_result.scalar() or 0

    # Total clips count (across all user jobs)
    total_clips_result = await db.execute(
        select(func.count(ClipRecord.id))
        .join(JobRecord, ClipRecord.job_id == JobRecord.id)
        .where(JobRecord.user_id == user.id)
    )
    total_clips = total_clips_result.scalar() or 0

    # Clips this month
    clips_this_month_result = await db.execute(
        select(func.count(ClipRecord.id))
        .join(JobRecord, ClipRecord.job_id == JobRecord.id)
        .where(JobRecord.user_id == user.id)
        .where(ClipRecord.created_at >= month_start)
    )
    clips_this_month = clips_this_month_result.scalar() or 0

    # Completed jobs count
    completed_jobs_result = await db.execute(
        select(func.count(JobRecord.id))
        .where(JobRecord.user_id == user.id)
        .where(JobRecord.status == "completed")
    )
    completed_jobs = completed_jobs_result.scalar() or 0

    return {
        "total_jobs": total_jobs,
        "jobs_this_month": jobs_this_month,
        "total_clips": total_clips,
        "clips_this_month": clips_this_month,
        "completed_jobs": completed_jobs,
        "member_since": user.created_at.isoformat(),
    }
