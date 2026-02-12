from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_admin
from app.database import get_db
from app.db_models import JobRecord, User

router = APIRouter(prefix="/admin", tags=["admin"])


class UpdateRoleRequest(BaseModel):
    role: str


@router.get("/users")
async def list_users(
    role: str | None = None,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    query = select(User)
    if role:
        query = query.where(User.role == role)
    query = query.order_by(User.created_at.desc())

    result = await db.execute(query)
    users = result.scalars().all()

    # Get job counts
    user_ids = [u.id for u in users]
    counts = {}
    if user_ids:
        count_result = await db.execute(
            select(JobRecord.user_id, func.count(JobRecord.id))
            .where(JobRecord.user_id.in_(user_ids))
            .group_by(JobRecord.user_id)
        )
        counts = dict(count_result.all())

    return {
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "name": u.name,
                "picture_url": u.picture_url,
                "role": u.role,
                "created_at": u.created_at.isoformat(),
                "job_count": counts.get(u.id, 0),
            }
            for u in users
        ]
    }


@router.patch("/users/{user_id}")
async def update_user_role(
    user_id: str,
    body: UpdateRoleRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if body.role not in ("pending", "approved", "admin"):
        raise HTTPException(status_code=400, detail="Invalid role")

    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot change your own role")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.role = body.role
    await db.commit()
    return {"ok": True, "role": user.role}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    await db.delete(user)
    await db.commit()
    return {"ok": True}


@router.get("/stats")
async def admin_stats(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    total_users = (await db.execute(select(func.count(User.id)))).scalar() or 0
    pending_users = (
        await db.execute(select(func.count(User.id)).where(User.role == "pending"))
    ).scalar() or 0
    total_jobs = (await db.execute(select(func.count(JobRecord.id)))).scalar() or 0

    return {
        "total_users": total_users,
        "pending_users": pending_users,
        "total_jobs": total_jobs,
    }
