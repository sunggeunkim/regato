from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db_models import User


async def ensure_admin(db: AsyncSession):
    admin_email = settings.admin_email
    if not admin_email:
        return

    result = await db.execute(select(User).where(User.role == "admin"))
    if result.scalar_one_or_none():
        return

    result = await db.execute(select(User).where(User.email == admin_email))
    user = result.scalar_one_or_none()
    if user:
        user.role = "admin"
    else:
        user = User(
            email=admin_email,
            name="Admin",
            google_id="__seed_placeholder__",
            role="admin",
        )
        db.add(user)

    await db.commit()
