import pytest
import pytest_asyncio
from datetime import datetime, timedelta, timezone
from httpx import ASGITransport, AsyncClient

from app.db_models import User, Session as SessionModel
from app.main import app


@pytest.mark.asyncio
async def test_expired_session(db):
    """Expired session token should return 401."""
    user = User(
        id="expired-user",
        email="expired@test.com",
        name="Expired",
        google_id="google-expired",
        role="approved",
    )
    db.add(user)
    await db.flush()

    session = SessionModel(
        id="expired-token",
        user_id="expired-user",
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db.add(session)
    await db.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": "expired-token"},
    ) as client:
        res = await client.get("/api/auth/me")
        assert res.status_code == 401


@pytest.mark.asyncio
async def test_invalid_session_token(anon_client):
    """Random session token should return 401."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": "completely-invalid-token"},
    ) as client:
        res = await client.get("/api/auth/me")
        assert res.status_code == 401


@pytest.mark.asyncio
async def test_no_cookie_at_all(anon_client):
    """Request with no session cookie should return 401."""
    res = await anon_client.get("/api/auth/me")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_session_for_deleted_user(db):
    """Session pointing to a deleted user should return 401."""
    user = User(
        id="ghost-user",
        email="ghost@test.com",
        name="Ghost",
        google_id="google-ghost",
        role="approved",
    )
    db.add(user)
    await db.flush()

    session = SessionModel(
        id="ghost-session",
        user_id="ghost-user",
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(session)
    await db.commit()

    # Delete the user but keep the session
    await db.delete(user)
    await db.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": "ghost-session"},
    ) as client:
        res = await client.get("/api/auth/me")
        assert res.status_code == 401
