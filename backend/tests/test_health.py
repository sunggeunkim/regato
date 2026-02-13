import pytest


@pytest.mark.asyncio
async def test_health_check(anon_client):
    res = await anon_client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_health_check_no_auth_required(anon_client):
    """Health endpoint should be accessible without authentication."""
    res = await anon_client.get("/api/health")
    assert res.status_code == 200
