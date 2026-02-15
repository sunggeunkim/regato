from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_tenant_role, require_approved
from app.database import get_db
from app.db_models import Tenant, TenantMembership, User

router = APIRouter(tags=["tenants"])


class CreateTenantBody(BaseModel):
    name: str


class UpdateTenantBody(BaseModel):
    name: str


class InviteMemberBody(BaseModel):
    email: str
    role: str = "member"


class UpdateMemberBody(BaseModel):
    role: str


@router.post("/tenants")
async def create_tenant(
    body: CreateTenantBody,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    tenant = Tenant(name=body.name)
    db.add(tenant)
    await db.flush()
    membership = TenantMembership(tenant_id=tenant.id, user_id=user.id, role="owner")
    db.add(membership)
    await db.commit()
    return {"id": tenant.id, "name": tenant.name}


@router.get("/tenants")
async def list_tenants(
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Tenant)
        .join(TenantMembership)
        .where(TenantMembership.user_id == user.id)
    )
    tenants = result.scalars().all()
    out = []
    for t in tenants:
        role_result = await db.execute(
            select(TenantMembership.role).where(
                TenantMembership.tenant_id == t.id,
                TenantMembership.user_id == user.id,
            )
        )
        out.append({"id": t.id, "name": t.name, "role": role_result.scalar_one()})
    return {"tenants": out}


@router.get("/tenants/{tenant_id}")
async def get_tenant(
    tenant_id: str,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role is None and user.role != "admin":
        raise HTTPException(status_code=404, detail="Tenant not found")

    result = await db.execute(
        select(Tenant)
        .where(Tenant.id == tenant_id)
        .options(selectinload(Tenant.memberships).selectinload(TenantMembership.user))
    )
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    members = [
        {
            "user_id": m.user_id,
            "email": m.user.email,
            "name": m.user.name,
            "picture_url": m.user.picture_url,
            "role": m.role,
            "joined_at": m.joined_at.isoformat(),
        }
        for m in tenant.memberships
    ]
    return {"id": tenant.id, "name": tenant.name, "members": members}


@router.patch("/tenants/{tenant_id}")
async def update_tenant(
    tenant_id: str,
    body: UpdateTenantBody,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Not authorized")

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    tenant.name = body.name
    await db.commit()
    return {"id": tenant.id, "name": tenant.name}


@router.delete("/tenants/{tenant_id}")
async def delete_tenant(
    tenant_id: str,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can delete the tenant")

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    await db.delete(tenant)
    await db.commit()
    return {"ok": True}


@router.post("/tenants/{tenant_id}/members")
async def invite_member(
    tenant_id: str,
    body: InviteMemberBody,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Not authorized")

    if body.role not in ("admin", "member", "viewer"):
        raise HTTPException(status_code=400, detail="Invalid role")

    result = await db.execute(select(User).where(User.email == body.email))
    target_user = result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    existing = await get_tenant_role(db, tenant_id, target_user.id)
    if existing is not None:
        raise HTTPException(status_code=400, detail="User is already a member")

    membership = TenantMembership(
        tenant_id=tenant_id, user_id=target_user.id, role=body.role
    )
    db.add(membership)
    await db.commit()
    return {
        "user_id": target_user.id,
        "email": target_user.email,
        "name": target_user.name,
        "role": body.role,
    }


@router.patch("/tenants/{tenant_id}/members/{member_user_id}")
async def update_member_role(
    tenant_id: str,
    member_user_id: str,
    body: UpdateMemberBody,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Not authorized")

    if body.role not in ("admin", "member", "viewer"):
        raise HTTPException(status_code=400, detail="Invalid role")

    result = await db.execute(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == member_user_id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=404, detail="Member not found")

    if membership.role == "owner":
        raise HTTPException(status_code=400, detail="Cannot change owner role")

    membership.role = body.role
    await db.commit()
    return {"user_id": member_user_id, "role": body.role}


@router.delete("/tenants/{tenant_id}/members/{member_user_id}")
async def remove_member(
    tenant_id: str,
    member_user_id: str,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    caller_role = await get_tenant_role(db, tenant_id, user.id)

    # Self-leave is allowed
    if member_user_id == user.id:
        if caller_role == "owner":
            raise HTTPException(status_code=400, detail="Owner cannot leave the tenant")
    else:
        if caller_role not in ("owner", "admin"):
            raise HTTPException(status_code=403, detail="Not authorized")

    result = await db.execute(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == member_user_id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status_code=404, detail="Member not found")

    if membership.role == "owner" and member_user_id != user.id:
        raise HTTPException(status_code=400, detail="Cannot remove the owner")

    # Clear active_tenant_id if the removed user had this as active
    target = await db.get(User, member_user_id)
    if target and target.active_tenant_id == tenant_id:
        target.active_tenant_id = None

    await db.delete(membership)
    await db.commit()
    return {"ok": True}


@router.post("/tenants/{tenant_id}/switch")
async def switch_tenant(
    tenant_id: str,
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    role = await get_tenant_role(db, tenant_id, user.id)
    if role is None:
        raise HTTPException(status_code=403, detail="Not a member of this tenant")

    user.active_tenant_id = tenant_id
    await db.commit()
    return {"active_tenant_id": tenant_id}


@router.post("/tenants/clear")
async def clear_active_tenant(
    user: User = Depends(require_approved),
    db: AsyncSession = Depends(get_db),
):
    user.active_tenant_id = None
    await db.commit()
    return {"active_tenant_id": None}
