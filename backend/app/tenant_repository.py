"""Tenant- and membership-aggregate persistence.

Functions flush; callers own the transaction boundary (``db.commit()``). Role
resolution for access checks lives in ``auth.get_tenant_role`` (the access seam);
this module owns entity reads and mutations.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db_models import Tenant, TenantMembership, User


async def create_tenant_with_owner(
    db: AsyncSession, *, name: str, owner_user_id: str
) -> Tenant:
    tenant = Tenant(name=name)
    db.add(tenant)
    await db.flush()
    db.add(TenantMembership(tenant_id=tenant.id, user_id=owner_user_id, role="owner"))
    await db.flush()
    return tenant


async def list_member_tenants_with_roles(
    db: AsyncSession, user_id: str
) -> list[tuple[Tenant, str]]:
    """Tenants the user belongs to, paired with their role in each."""
    result = await db.execute(
        select(Tenant, TenantMembership.role)
        .join(TenantMembership, TenantMembership.tenant_id == Tenant.id)
        .where(TenantMembership.user_id == user_id)
    )
    return [(tenant, role) for tenant, role in result.all()]


async def get_tenant(db: AsyncSession, tenant_id: str) -> Tenant | None:
    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    return result.scalar_one_or_none()


async def get_tenant_with_members(db: AsyncSession, tenant_id: str) -> Tenant | None:
    result = await db.execute(
        select(Tenant)
        .where(Tenant.id == tenant_id)
        .options(selectinload(Tenant.memberships).selectinload(TenantMembership.user))
    )
    return result.scalar_one_or_none()


async def delete_tenant(db: AsyncSession, tenant: Tenant) -> None:
    await db.delete(tenant)
    await db.flush()


async def get_membership(
    db: AsyncSession, tenant_id: str, user_id: str
) -> TenantMembership | None:
    result = await db.execute(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def add_membership(
    db: AsyncSession, *, tenant_id: str, user_id: str, role: str
) -> TenantMembership:
    membership = TenantMembership(tenant_id=tenant_id, user_id=user_id, role=role)
    db.add(membership)
    await db.flush()
    return membership


async def delete_membership(db: AsyncSession, membership: TenantMembership) -> None:
    await db.delete(membership)
    await db.flush()


async def find_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()
