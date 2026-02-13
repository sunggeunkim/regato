import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db_models import User, Session as SessionModel, JobRecord
from app.main import app


@pytest_asyncio.fixture
async def second_user(db):
    user = User(
        id="user-2",
        email="user2@test.com",
        name="Second User",
        google_id="google-user2",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def second_client(second_user, db):
    from datetime import datetime, timedelta, timezone
    import secrets

    token = secrets.token_urlsafe(32)
    session = SessionModel(
        id=token,
        user_id=second_user.id,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.add(session)
    await db.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest.mark.asyncio
async def test_user_cannot_see_other_users_projects(user_client, second_client):
    # User 1 creates a project
    res = await user_client.post("/api/projects", json={"name": "Secret Project"})
    project_id = res.json()["id"]

    # User 2 cannot see it
    res = await second_client.get("/api/projects")
    assert len(res.json()["projects"]) == 0

    # User 2 cannot access it directly
    res = await second_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_modify_other_users_project(user_client, second_client):
    res = await user_client.post("/api/projects", json={"name": "Private"})
    project_id = res.json()["id"]

    res = await second_client.patch(
        f"/api/projects/{project_id}", json={"name": "Hacked"}
    )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_delete_other_users_project(user_client, second_client):
    res = await user_client.post("/api/projects", json={"name": "Keep"})
    project_id = res.json()["id"]

    res = await second_client.delete(f"/api/projects/{project_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_see_other_users_jobs(user_client, second_client, db):
    job = JobRecord(
        id="private-job",
        user_id="user-1",
        source_type="youtube",
        status="complete",
    )
    db.add(job)
    await db.commit()

    # User 2 list shows nothing
    res = await second_client.get("/api/jobs")
    assert len(res.json()["jobs"]) == 0

    # User 2 cannot access directly
    res = await second_client.get("/api/jobs/private-job")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_user_cannot_see_other_users_tags(user_client, second_client):
    res = await user_client.post("/api/tags", json={"name": "secret-tag"})
    tag_id = res.json()["id"]

    res = await second_client.get("/api/tags")
    assert len(res.json()["tags"]) == 0

    # Cannot modify or delete
    res = await second_client.patch(f"/api/tags/{tag_id}", json={"name": "stolen"})
    assert res.status_code == 404

    res = await second_client.delete(f"/api/tags/{tag_id}")
    assert res.status_code == 404
