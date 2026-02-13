import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db_models import User
from app.seed import ensure_admin


@pytest.mark.asyncio
async def test_ensure_admin_creates_admin(db):
    """Seed creates admin user when none exists."""
    await ensure_admin(db)

    result = await db.execute(select(User).where(User.role == "admin"))
    admin = result.scalar_one_or_none()
    assert admin is not None
    assert admin.email == "admin@test.com"
    assert admin.role == "admin"


@pytest.mark.asyncio
async def test_ensure_admin_idempotent(db):
    """Running seed twice doesn't create duplicate admins."""
    await ensure_admin(db)
    await ensure_admin(db)

    result = await db.execute(select(User).where(User.role == "admin"))
    admins = result.scalars().all()
    assert len(admins) == 1


@pytest.mark.asyncio
async def test_ensure_admin_promotes_existing_user(db):
    """If user with admin email already exists as pending, promote them."""
    user = User(
        email="admin@test.com",
        name="Pending Admin",
        google_id="some-google-id",
        role="pending",
    )
    db.add(user)
    await db.commit()

    await ensure_admin(db)

    result = await db.execute(select(User).where(User.email == "admin@test.com"))
    admin = result.scalar_one()
    assert admin.role == "admin"
