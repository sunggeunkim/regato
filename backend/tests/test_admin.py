import pytest

from app.db_models import User


@pytest.mark.asyncio
async def test_admin_list_users(admin_client, admin_user):
    res = await admin_client.get("/api/admin/users")
    assert res.status_code == 200
    users = res.json()["users"]
    assert len(users) >= 1
    emails = [u["email"] for u in users]
    assert admin_user.email in emails


@pytest.mark.asyncio
async def test_admin_list_users_filter_role(admin_client, approved_user):
    res = await admin_client.get("/api/admin/users?role=approved")
    assert res.status_code == 200
    users = res.json()["users"]
    assert all(u["role"] == "approved" for u in users)


@pytest.mark.asyncio
async def test_admin_update_user_role(admin_client, db):
    # Create a pending user
    user = User(
        id="change-role-user",
        email="change@test.com",
        name="Change Role",
        google_id="google-change",
        role="pending",
    )
    db.add(user)
    await db.commit()

    res = await admin_client.patch(
        f"/api/admin/users/{user.id}",
        json={"role": "approved"},
    )
    assert res.status_code == 200
    assert res.json()["role"] == "approved"


@pytest.mark.asyncio
async def test_admin_cannot_change_own_role(admin_client, admin_user):
    res = await admin_client.patch(
        f"/api/admin/users/{admin_user.id}",
        json={"role": "approved"},
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_admin_delete_user(admin_client, db):
    user = User(
        id="delete-me",
        email="delete@test.com",
        name="Delete Me",
        google_id="google-delete",
        role="approved",
    )
    db.add(user)
    await db.commit()

    res = await admin_client.delete(f"/api/admin/users/{user.id}")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_admin_cannot_delete_self(admin_client, admin_user):
    res = await admin_client.delete(f"/api/admin/users/{admin_user.id}")
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_admin_stats(admin_client):
    res = await admin_client.get("/api/admin/stats")
    assert res.status_code == 200
    data = res.json()
    assert "total_users" in data
    assert "pending_users" in data
    assert "total_jobs" in data


@pytest.mark.asyncio
async def test_non_admin_cannot_access(user_client):
    res = await user_client.get("/api/admin/users")
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_anon_cannot_access_admin(anon_client):
    res = await anon_client.get("/api/admin/users")
    assert res.status_code == 401
