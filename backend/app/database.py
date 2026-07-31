from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

engine = create_async_engine(
    settings.database_url,
    echo=False,
    # asyncpg connections silently die when the network or Postgres kills
    # them mid-pool (WSL2 NAT, LB idle timeouts, server-side cleanup).
    # pre_ping detects dead connections on checkout; recycle proactively
    # closes ones older than 30 min so we don't notice the death.
    pool_pre_ping=True,
    pool_recycle=1800,
)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session_maker():
    """The session factory, as a dependency.

    Background tasks outlive the request that started them, so they cannot hold
    the request's session - they need to open their own. Taking the factory as a
    dependency (rather than importing the module-level one) keeps those tasks
    pointed at whatever database the request itself was using.
    """
    return AsyncSessionLocal


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
