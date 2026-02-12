import pytest


@pytest.mark.asyncio
async def test_me_unauthenticated(anon_client):
    res = await anon_client.get("/api/auth/me")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_me_authenticated(user_client, approved_user):
    res = await user_client.get("/api/auth/me")
    assert res.status_code == 200
    data = res.json()
    assert data["email"] == approved_user.email
    assert data["role"] == "approved"


@pytest.mark.asyncio
async def test_me_admin(admin_client, admin_user):
    res = await admin_client.get("/api/auth/me")
    assert res.status_code == 200
    assert res.json()["role"] == "admin"


@pytest.mark.asyncio
async def test_logout(user_client):
    res = await user_client.post("/api/auth/logout")
    assert res.status_code == 200
    # After logout, /me should fail
    res = await user_client.get("/api/auth/me")
    assert res.status_code == 401
