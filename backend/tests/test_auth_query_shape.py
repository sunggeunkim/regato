"""What it costs to find out who is making a request.

Every authenticated endpoint in this app depends on ``get_current_user``, so
this is the most-executed query there is: it runs once before the handler on
every clip download, every range request a video player makes and every cell in
the scene picker's grid. It used to be two statements - look the session up by
its cookie, then look the user up by the id that session carries - which is two
round trips to answer one question. A session's whole reason to exist is to
name a user, so the join belongs in the database.

These tests pin the one statement, and the three answers that have to survive
collapsing two lookups into one: no cookie, no live session, and a session that
outlived the account it names.
"""

from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, event

from app.db_models import Session as SessionModel, User
from app.main import app


class _Queries:
    """Every SQL statement the app ran inside the ``with`` block."""

    def __init__(self):
        self.statements: list[str] = []

    def __enter__(self):
        from tests.conftest import test_engine

        self._engine = test_engine.sync_engine

        def record(conn, cursor, statement, params, context, executemany):
            self.statements.append(statement)

        self._record = record
        event.listen(self._engine, "before_cursor_execute", record)
        return self

    def __exit__(self, *exc):
        event.remove(self._engine, "before_cursor_execute", self._record)
        return False

    @property
    def auth_reads(self) -> list[str]:
        """Statements that read the session or the user - the auth check's own."""
        return [
            s
            for s in self.statements
            if "FROM sessions" in s or s.strip().startswith("SELECT users.")
        ]


async def _client_for(token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    )


@pytest.mark.asyncio
async def test_authenticating_a_request_takes_one_statement(user_client):
    """The session and the user come back together, not one after the other."""
    with _Queries() as q:
        res = await user_client.get("/api/tags")

    assert res.status_code == 200
    assert len(q.auth_reads) == 1, q.auth_reads


@pytest.mark.asyncio
async def test_the_one_statement_reads_both_tables(user_client):
    """It is a join, not a session lookup that quietly lost the user."""
    with _Queries() as q:
        await user_client.get("/api/tags")

    statement = q.auth_reads[0]
    assert "FROM sessions" in statement
    assert "JOIN users" in statement
    assert "users.email" in statement


@pytest.mark.asyncio
async def test_a_request_with_no_cookie_is_not_authenticated(anon_client):
    res = await anon_client.get("/api/tags")
    assert res.status_code == 401
    assert res.json()["detail"] == "Not authenticated"


@pytest.mark.asyncio
async def test_a_cookie_naming_no_session_is_refused(db):
    async with await _client_for("nobody-issued-this") as client:
        res = await client.get("/api/tags")
    assert res.status_code == 401
    assert res.json()["detail"] == "Session expired"


@pytest.mark.asyncio
async def test_an_expired_session_is_refused(db, approved_user):
    db.add(
        SessionModel(
            id="stale-token",
            user_id=approved_user.id,
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
    )
    await db.commit()

    async with await _client_for("stale-token") as client:
        res = await client.get("/api/tags")

    assert res.status_code == 401
    assert res.json()["detail"] == "Session expired"


@pytest.mark.asyncio
async def test_a_session_that_outlived_its_user_is_refused(db, approved_user):
    """The outer join is what keeps this answer distinct from 'no session'.

    An inner join would report a deleted account as an expired session, which
    is the wrong thing to tell the person holding the cookie.
    """
    db.add(
        SessionModel(
            id="orphan-token",
            user_id=approved_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )
    )
    await db.commit()
    await db.execute(delete(User).where(User.id == approved_user.id))
    await db.commit()

    async with await _client_for("orphan-token") as client:
        res = await client.get("/api/tags")

    assert res.status_code == 401
    assert res.json()["detail"] == "User not found"


@pytest.mark.asyncio
async def test_the_authenticated_user_can_still_be_written_to(user_client, db, approved_user):
    """The join hands back a live ORM user, not a read-only row.

    Handlers mutate the caller - switching workspace writes
    ``user.active_tenant_id`` and commits - so the user has to be attached to
    the request's session, which a plain column select would not give.
    """
    res = await user_client.post("/api/tenants", json={"name": "A workspace"})
    assert res.status_code == 200
    tenant_id = res.json()["id"]

    res = await user_client.post(f"/api/tenants/{tenant_id}/switch")
    assert res.status_code == 200

    await db.refresh(approved_user)
    assert approved_user.active_tenant_id == tenant_id
