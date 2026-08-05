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

    SQLite is left alone: its pools take neither option (a memory database is
    one connection by definition), and the test suite runs on it.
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


async def release_session(db: AsyncSession) -> None:
    """Hand this request's database connection back, before the response streams.

    A handler that answers with a *stream* has not finished when it returns: the
    body is produced afterwards, by the response, one chunk at a time. FastAPI
    closes a ``yield`` dependency only once that last chunk has gone, so the
    session ``get_db`` opened - and the pooled connection its first query checked
    out, inside an open transaction - is held for the whole of it.

    That is a long time for the responses this app streams for their own
    reasons. The progress channel (``GET /api/jobs/{id}/events``) lives as long
    as the run it reports on, which for an hour of video is minutes, and the run
    itself draws its hundred-odd writes from the same pool. Measured against
    PostgreSQL 16, twenty job pages open on running jobs held all twenty of the
    pool's connections, every one of them *idle in transaction* - the worse half,
    because it also pins the database's oldest snapshot and so stops PostgreSQL
    reclaiming the rows those hundred progress updates leave behind. A further
    page view's twenty concurrent requests then took 368 ms and opened nine fresh
    PostgreSQL connections, against 126 ms and none once the streams own nothing.

    It is a long time for the rest too, and for a reason no server-side
    measurement shows: a file response is paced by whoever is reading it, so a
    clip's video going to a phone on a slow link holds a connection for as long
    as the phone takes. A job page asks for twenty of those at once.

    So a handler releases the session as its last database act, and the stream
    runs owning nothing. ``close()`` is what does it - the connection goes back
    to the pool and the objects already loaded stay readable, detached. The
    dependency's own ``commit()`` at teardown then costs nothing: a closed
    session with no transaction acquires no connection to commit.
    """
    await db.close()
