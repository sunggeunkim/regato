import json

import pytest

from app.db_models import Project


@pytest.mark.asyncio
async def test_upload_overlay_intro(user_client, db):
    project = Project(id="ov-proj-1", user_id="user-1", name="Overlay Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/ov-proj-1/overlays",
        data={"overlay_type": "intro", "duration": "3.0"},
        files={"file": ("logo.png", b"fake-image-data", "image/png")},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["overlay_type"] == "intro"
    assert data["media_type"] == "image"
    assert data["original_name"] == "logo.png"
    assert data["duration"] == 3.0


@pytest.mark.asyncio
async def test_upload_overlay_outro_video(user_client, db):
    project = Project(id="ov-proj-2", user_id="user-1", name="Overlay Test 2")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/ov-proj-2/overlays",
        data={"overlay_type": "outro", "duration": "5.0"},
        files={"file": ("outro.mp4", b"fake-video-data", "video/mp4")},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["overlay_type"] == "outro"
    assert data["media_type"] == "video"


@pytest.mark.asyncio
async def test_upload_overlay_invalid_type(user_client, db):
    project = Project(id="ov-proj-3", user_id="user-1", name="Overlay Test 3")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/ov-proj-3/overlays",
        data={"overlay_type": "middle", "duration": "2.0"},
        files={"file": ("file.png", b"data", "image/png")},
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_list_overlays(user_client, db):
    project = Project(id="ov-proj-4", user_id="user-1", name="Overlay Test 4")
    db.add(project)
    await db.commit()

    await user_client.post(
        "/api/projects/ov-proj-4/overlays",
        data={"overlay_type": "intro", "duration": "2.0"},
        files={"file": ("intro.png", b"data", "image/png")},
    )
    await user_client.post(
        "/api/projects/ov-proj-4/overlays",
        data={"overlay_type": "outro", "duration": "3.0"},
        files={"file": ("outro.png", b"data", "image/png")},
    )

    res = await user_client.get("/api/projects/ov-proj-4/overlays")
    assert res.status_code == 200
    overlays = res.json()["overlays"]
    assert len(overlays) == 2


@pytest.mark.asyncio
async def test_delete_overlay(user_client, db):
    project = Project(id="ov-proj-5", user_id="user-1", name="Overlay Test 5")
    db.add(project)
    await db.commit()

    upload_res = await user_client.post(
        "/api/projects/ov-proj-5/overlays",
        data={"overlay_type": "intro", "duration": "2.0"},
        files={"file": ("delete_me.png", b"data", "image/png")},
    )
    overlay_id = upload_res.json()["id"]

    res = await user_client.delete(f"/api/overlays/{overlay_id}")
    assert res.status_code == 200
    assert res.json()["ok"] is True

    # Verify it's gone
    res = await user_client.get("/api/projects/ov-proj-5/overlays")
    assert len(res.json()["overlays"]) == 0


@pytest.mark.asyncio
async def test_overlay_requires_auth(anon_client):
    res = await anon_client.post(
        "/api/projects/any/overlays",
        data={"overlay_type": "intro", "duration": "2.0"},
        files={"file": ("file.png", b"data", "image/png")},
    )
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_overlay_project_ownership(user_client, admin_client, db):
    project = Project(id="ov-proj-6", user_id="admin-1", name="Admin Overlay")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/ov-proj-6/overlays",
        data={"overlay_type": "intro", "duration": "2.0"},
        files={"file": ("file.png", b"data", "image/png")},
    )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_create_job_with_overlay_config(user_client, db):
    project = Project(id="ov-proj-7", user_id="user-1", name="Overlay Job Test")
    db.add(project)
    await db.commit()

    config = {
        "intro_overlay_id": "some-intro-id",
        "intro_duration": 2.5,
        "outro_overlay_id": "some-outro-id",
        "outro_duration": 3.0,
    }
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "ov-proj-7",
            "overlay_config": json.dumps(config),
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    data = res.json()
    assert data["overlay_config"] is not None
    assert data["overlay_config"]["intro_overlay_id"] == "some-intro-id"
    assert data["overlay_config"]["outro_duration"] == 3.0
