import pytest

@pytest.mark.asyncio
async def test_connect_social_placeholder(user_client):
    res = await user_client.post("/api/social/connect/instagram")
    assert res.status_code == 200
    assert res.json()["status"] == "not_implemented"

@pytest.mark.asyncio
async def test_list_social_accounts(user_client):
    res = await user_client.get("/api/social/accounts")
    assert res.status_code == 200
    assert "accounts" in res.json()

@pytest.mark.asyncio
async def test_social_requires_auth(anon_client):
    res = await anon_client.get("/api/social/accounts")
    assert res.status_code == 401
