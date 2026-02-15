import pytest
from unittest.mock import patch

@pytest.mark.asyncio
async def test_video_preview_missing_url(user_client):
    res = await user_client.post("/api/video-preview", json={})
    assert res.status_code == 400

@pytest.mark.asyncio
async def test_video_preview_requires_auth(anon_client):
    res = await anon_client.post("/api/video-preview", json={"url": "https://youtube.com/watch?v=test"})
    assert res.status_code == 401
