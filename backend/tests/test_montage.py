import pytest

@pytest.mark.asyncio
async def test_create_montage_requires_clip_ids(user_client):
    res = await user_client.post("/api/montage", json={"clip_ids": [], "transition": "cut"})
    assert res.status_code == 400

@pytest.mark.asyncio
async def test_get_montage_not_found(user_client):
    res = await user_client.get("/api/montage/nonexistent")
    assert res.status_code == 404

@pytest.mark.asyncio
async def test_montage_requires_auth(anon_client):
    res = await anon_client.post("/api/montage", json={"clip_ids": ["a", "b"]})
    assert res.status_code == 401
