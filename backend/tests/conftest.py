import asyncio
import os
import shutil
import tempfile

# Route file writes to a throwaway directory. Without this, tests write into the
# developer's real ./data and leftovers from one run leak into the next.
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="regato-tests-")
os.environ["DATA_DIR"] = _TEST_DATA_DIR

# Use SQLite for tests
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["GOOGLE_CLIENT_ID"] = "test-client-id"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-client-secret"
os.environ["SESSION_SECRET_KEY"] = "test-secret-key"
os.environ["ADMIN_EMAIL"] = "admin@test.com"
os.environ["OPENAI_API_KEY"] = "test-key"
os.environ["STORAGE_BACKEND"] = "local"  # Force local storage for tests

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database import Base, get_db, get_session_maker
from app.db_models import User, Session as SessionModel
from app.main import app

# Test database engine
test_engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
TestSessionLocal = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def override_get_db():
    async with TestSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


app.dependency_overrides[get_db] = override_get_db
# Background tasks open their own sessions; point them at the test engine too,
# or they would run against the real (unmigrated) database.
app.dependency_overrides[get_session_maker] = lambda: TestSessionLocal


@pytest.fixture(autouse=True)
def _reset_storage_backend_singleton():
    """The storage backend singleton is module-level and survives across tests.
    Reset it before each test so that one test's cached backend doesn't leak
    into the next (e.g., an S3 instance from a moto-backed test surviving into
    a default-mode test)."""
    from app.services import storage
    storage._backend_instance = None
    yield
    storage._backend_instance = None


@pytest.fixture(autouse=True)
def _no_stray_pipelines(request):
    """Keep a route test from starting a real pipeline behind its back.

    Every launch site fires the pipeline with asyncio.create_task and now hands
    it the test's own session factory, so a background run reaches the test
    database. A test that only checks a response would therefore also start a
    real YouTube download and a real transcription, which carry on after the
    test ends, reach the network, and write to tables the next test has already
    cleared. Tests that genuinely want a pipeline mark themselves
    ``real_pipeline`` and stub the stages they care about.

    The route handlers import run_pipeline at call time, so replacing the module
    attribute reaches all five of them, while tests that imported the function
    themselves still get the real one.
    """
    if request.node.get_closest_marker("real_pipeline"):
        yield
        return

    from app.services import pipeline

    async def _do_not_run(job_id, source, *, deps=None):
        return None

    original = pipeline.run_pipeline
    pipeline.run_pipeline = _do_not_run
    try:
        yield
    finally:
        pipeline.run_pipeline = original


@pytest.fixture(scope="session", autouse=True)
def _cleanup_test_data_dir():
    yield
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _setup_schema():
    """Create the schema once per test session (DDL is the slowest part)."""
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture(autouse=True)
async def setup_db(_setup_schema):
    """Clear every table before each test for full isolation, without DDL."""
    yield
    async with test_engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            await conn.execute(table.delete())


@pytest_asyncio.fixture
async def db():
    async with TestSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def admin_user(db):
    user = User(
        id="admin-1",
        email="admin@test.com",
        name="Admin",
        google_id="google-admin",
        role="admin",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def approved_user(db):
    user = User(
        id="user-1",
        email="user@test.com",
        name="Test User",
        google_id="google-user",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def other_approved_user(db):
    """A second approved account, for proving one person's work is not another's."""
    user = User(
        id="user-2",
        email="other@test.com",
        name="Other User",
        google_id="google-other",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def pending_user(db):
    user = User(
        id="pending-1",
        email="pending@test.com",
        name="Pending User",
        google_id="google-pending",
        role="pending",
    )
    db.add(user)
    await db.commit()
    return user


async def _create_session_for(db, user_id):
    from datetime import datetime, timedelta, timezone
    import secrets

    token = secrets.token_urlsafe(32)
    session = SessionModel(
        id=token,
        user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(session)
    await db.commit()
    return token


@pytest_asyncio.fixture
async def admin_client(admin_user, db):
    token = await _create_session_for(db, admin_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def user_client(approved_user, db):
    token = await _create_session_for(db, approved_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def other_user_client(other_approved_user, db):
    token = await _create_session_for(db, other_approved_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def pending_client(pending_user, db):
    token = await _create_session_for(db, pending_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def anon_client():
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        yield client
