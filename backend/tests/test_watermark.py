import pytest
from app.db_models import Project

@pytest.mark.asyncio
async def test_upload_watermark(user_client, db):
    project = Project(id="wm-proj-1", user_id="user-1", name="Watermark Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/wm-proj-1/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("logo.png", b"fake-image-data", "image/png")},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["position"] == "bottom-right"
    assert data["opacity"] == 0.5
    assert data["original_name"] == "logo.png"

@pytest.mark.asyncio
async def test_get_watermark(user_client, db):
    project = Project(id="wm-proj-2", user_id="user-1", name="Watermark Test 2")
    db.add(project)
    await db.commit()

    await user_client.post(
        "/api/projects/wm-proj-2/watermark",
        data={"position": "top-left", "opacity": "0.3"},
        files={"file": ("logo2.png", b"data", "image/png")},
    )

    res = await user_client.get("/api/projects/wm-proj-2/watermark")
    assert res.status_code == 200
    assert res.json()["watermark"]["position"] == "top-left"

@pytest.mark.asyncio
async def test_delete_watermark(user_client, db):
    project = Project(id="wm-proj-3", user_id="user-1", name="Watermark Test 3")
    db.add(project)
    await db.commit()

    upload_res = await user_client.post(
        "/api/projects/wm-proj-3/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("logo3.png", b"data", "image/png")},
    )
    wm_id = upload_res.json()["id"]

    res = await user_client.delete(f"/api/watermarks/{wm_id}")
    assert res.status_code == 200

    res = await user_client.get("/api/projects/wm-proj-3/watermark")
    assert res.json()["watermark"] is None

@pytest.mark.asyncio
async def test_watermark_requires_auth(anon_client):
    res = await anon_client.get("/api/projects/any/watermark")
    assert res.status_code == 401
