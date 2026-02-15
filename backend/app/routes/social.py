from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.database import get_db
from app.db_models import ClipExportRecord, ClipPerformance, ClipRecord, SocialAccount, User

router = APIRouter()


@router.post("/social/connect/{platform}")
async def connect_platform(
    platform: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    valid_platforms = {"instagram", "youtube", "tiktok", "twitter"}
    if platform not in valid_platforms:
        raise HTTPException(
            status_code=400,
            detail=f"platform must be one of: {', '.join(sorted(valid_platforms))}",
        )

    return {"status": "not_implemented", "platform": platform}


@router.get("/social/accounts")
async def list_accounts(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(SocialAccount)
        .where(SocialAccount.user_id == user.id)
        .order_by(SocialAccount.connected_at.desc())
    )
    accounts = result.scalars().all()

    return {
        "accounts": [
            {
                "id": a.id,
                "platform": a.platform,
                "platform_user_id": a.platform_user_id,
                "connected_at": a.connected_at.isoformat(),
            }
            for a in accounts
        ]
    }


@router.delete("/social/accounts/{account_id}")
async def disconnect_account(
    account_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    result = await db.execute(
        select(SocialAccount).where(
            SocialAccount.id == account_id, SocialAccount.user_id == user.id
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Social account not found")

    await db.delete(account)
    await db.commit()

    return {"ok": True}


@router.get("/clips/{clip_id}/performance")
async def get_clip_performance(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    # Verify clip belongs to user via job ownership
    result = await db.execute(
        select(ClipRecord)
        .where(ClipRecord.id == clip_id)
    )
    clip = result.scalar_one_or_none()
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    from app.db_models import JobRecord
    result = await db.execute(
        select(JobRecord).where(JobRecord.id == clip.job_id)
    )
    job = result.scalar_one_or_none()
    if not job or (job.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Get performance metrics for all exports of this clip
    result = await db.execute(
        select(ClipExportRecord).where(ClipExportRecord.clip_id == clip_id)
    )
    exports = result.scalars().all()
    export_ids = [e.id for e in exports]

    performance_data = []
    if export_ids:
        result = await db.execute(
            select(ClipPerformance)
            .where(ClipPerformance.clip_export_id.in_(export_ids))
            .order_by(ClipPerformance.fetched_at.desc())
        )
        metrics = result.scalars().all()

        # Build a lookup from export_id to platform
        export_platform = {e.id: e.platform for e in exports}

        performance_data = [
            {
                "id": m.id,
                "clip_export_id": m.clip_export_id,
                "platform": export_platform.get(m.clip_export_id, "unknown"),
                "views": m.views,
                "likes": m.likes,
                "comments": m.comments,
                "shares": m.shares,
                "fetched_at": m.fetched_at.isoformat(),
            }
            for m in metrics
        ]

    return {
        "clip_id": clip_id,
        "performance": performance_data,
    }
