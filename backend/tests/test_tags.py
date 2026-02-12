import pytest


@pytest.mark.asyncio
async def test_create_and_list_tags(user_client):
    # Create
    res = await user_client.post(
        "/api/tags",
        json={"name": "important", "color": "#ef4444"},
    )
    assert res.status_code == 200
    tag = res.json()
    assert tag["name"] == "important"
    assert tag["color"] == "#ef4444"
    tag_id = tag["id"]

    # List
    res = await user_client.get("/api/tags")
    assert res.status_code == 200
    tags = res.json()["tags"]
    assert len(tags) == 1
    assert tags[0]["id"] == tag_id


@pytest.mark.asyncio
async def test_update_tag(user_client):
    res = await user_client.post("/api/tags", json={"name": "old"})
    tag_id = res.json()["id"]

    res = await user_client.patch(
        f"/api/tags/{tag_id}",
        json={"name": "new", "color": "#22c55e"},
    )
    assert res.status_code == 200

    res = await user_client.get("/api/tags")
    tag = res.json()["tags"][0]
    assert tag["name"] == "new"
    assert tag["color"] == "#22c55e"


@pytest.mark.asyncio
async def test_delete_tag(user_client):
    res = await user_client.post("/api/tags", json={"name": "temp"})
    tag_id = res.json()["id"]

    res = await user_client.delete(f"/api/tags/{tag_id}")
    assert res.status_code == 200

    res = await user_client.get("/api/tags")
    assert len(res.json()["tags"]) == 0


@pytest.mark.asyncio
async def test_tags_require_auth(anon_client):
    res = await anon_client.get("/api/tags")
    assert res.status_code == 401
