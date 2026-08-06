from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

# What one page of this app asks for at once. A job page draws a card per clip
# and every card fetches its own poster, so the requests arrive together rather
# than one after another, and the pool has to be at least this wide for none of
# them to have to open a connection of its own.
PAGE_FANOUT = 20


def pool_options(database_url: str) -> dict:
    """How many connections to keep, for a database that pools them at all.

    A page of this app is not one request, it is a fan-out: a job page draws a
    card per clip and each card asks for its own poster, so twenty authenticated
    requests arrive in the same instant and every one of them needs a connection
    for the length of its session lookup. SQLAlchemy's pool holds five by
    default, and a request that finds it empty opens a connection of its own -
    an *overflow* connection, which is closed again the moment it is handed
    back. So a burst wider than the pool pays a full PostgreSQL handshake per
    extra request, on every page view for ever, and the requests past the
    overflow limit wait for a slot on top of that.

    That handshake is not small next to what these requests came to do: 30.7 ms
    to connect against 0.75 ms for the access check itself. Measured end to end
    through the app against PostgreSQL 16, one job page's twenty concurrent
    clip-file requests took 342.5 ms with the default five and 59.1 ms with a
    pool wide enough to hold them, and twelve such page views opened 134 new
    connections against 19 - the 19 being the pool filling once.

    So the number to pick is the width of the fan-out, not the average number of
    requests in flight; ``db_max_overflow`` is headroom above that rather than
    the thing doing the work. The pipeline opens its own sessions from this same
    pool - around a hundred small writes per run - which is the other reason to
    leave room above the page.

    SQLite is left alone, and for two different reasons depending on the URL.
    A memory database is served by ``StaticPool``, which rejects these
    arguments outright - and the test suite runs on exactly that, so handing
    them over would not be a slow app but one that will not import. A
    file-backed SQLite is served by a queue pool that accepts them and would
    then hold twenty connections open to a local file for nothing. Neither
    wants them, so neither gets them.
    """
    if database_url.startswith("sqlite"):
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
    }


engine = create_async_engine(
    settings.database_url,
    echo=False,
    # asyncpg connections silently die when the network or Postgres kills
    # them mid-pool (WSL2 NAT, LB idle timeouts, server-side cleanup).
    # pre_ping detects dead connections on checkout; recycle proactively
    # closes ones older than 30 min so we don't notice the death.
    pool_pre_ping=True,
    pool_recycle=1800,
    **pool_options(settings.database_url),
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
