import pytest

@pytest.mark.asyncio
async def test_list_voices(user_client):
    res = await user_client.get("/api/tts/voices")
    assert res.status_code == 200
    voices = res.json()["voices"]
    assert len(voices) > 0
    assert voices[0]["id"] == "alloy"

@pytest.mark.asyncio
async def test_generate_tts_missing_text(user_client):
    res = await user_client.post("/api/tts/generate", json={"voice_id": "alloy"})
    assert res.status_code == 422

@pytest.mark.asyncio
async def test_tts_requires_auth(anon_client):
    res = await anon_client.get("/api/tts/voices")
    assert res.status_code == 401
