import io
import json

import pytest

from app.db_models import Project


@pytest.mark.asyncio
async def test_upload_audio(user_client, db):
    project = Project(id="audio-proj-1", user_id="user-1", name="Audio Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/audio-proj-1/audio",
        files={"file": ("test.mp3", b"fake-audio-data", "audio/mpeg")},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["original_name"] == "test.mp3"
    assert data["file_size_bytes"] == len(b"fake-audio-data")
    assert "id" in data


@pytest.mark.asyncio
async def test_list_audio(user_client, db):
    project = Project(id="audio-proj-2", user_id="user-1", name="Audio Test 2")
    db.add(project)
    await db.commit()

    # Upload 2 tracks
    await user_client.post(
        "/api/projects/audio-proj-2/audio",
        files={"file": ("track1.mp3", b"data1", "audio/mpeg")},
    )
    await user_client.post(
        "/api/projects/audio-proj-2/audio",
        files={"file": ("track2.mp3", b"data2", "audio/mpeg")},
    )

    res = await user_client.get("/api/projects/audio-proj-2/audio")
    assert res.status_code == 200
    tracks = res.json()["tracks"]
    assert len(tracks) == 2


@pytest.mark.asyncio
async def test_delete_audio(user_client, db):
    project = Project(id="audio-proj-3", user_id="user-1", name="Audio Test 3")
    db.add(project)
    await db.commit()

    upload_res = await user_client.post(
        "/api/projects/audio-proj-3/audio",
        files={"file": ("delete_me.mp3", b"data", "audio/mpeg")},
    )
    track_id = upload_res.json()["id"]

    res = await user_client.delete(f"/api/audio/{track_id}")
    assert res.status_code == 200
    assert res.json()["ok"] is True

    # Verify it's gone
    res = await user_client.get("/api/projects/audio-proj-3/audio")
    assert len(res.json()["tracks"]) == 0


@pytest.mark.asyncio
async def test_audio_requires_auth(anon_client, db):
    res = await anon_client.post(
        "/api/projects/any/audio",
        files={"file": ("test.mp3", b"data", "audio/mpeg")},
    )
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_audio_project_ownership(user_client, admin_client, db):
    # Project belongs to admin
    project = Project(id="audio-proj-4", user_id="admin-1", name="Admin Audio")
    db.add(project)
    await db.commit()

    # User tries to upload - should get 404
    res = await user_client.post(
        "/api/projects/audio-proj-4/audio",
        files={"file": ("test.mp3", b"data", "audio/mpeg")},
    )
    assert res.status_code == 404

    # User tries to list - should get 404
    res = await user_client.get("/api/projects/audio-proj-4/audio")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_create_job_with_audio_config(user_client, db):
    project = Project(id="audio-proj-5", user_id="user-1", name="Audio Job Test")
    db.add(project)
    await db.commit()

    config = {
        "audio_track_id": "some-track-id",
        "volume": 0.2,
        "fade_in_seconds": 1.5,
        "fade_out_seconds": 2.0,
    }
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "audio-proj-5",
            "audio_config": json.dumps(config),
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    data = res.json()
    assert data["audio_config"] is not None
    assert data["audio_config"]["audio_track_id"] == "some-track-id"


@pytest.mark.asyncio
async def test_audio_config_requires_track_id(user_client, db):
    project = Project(id="audio-proj-6", user_id="user-1", name="Audio Config Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "audio-proj-6",
            "audio_config": json.dumps({"volume": 0.5}),
        },
    )
    assert res.status_code == 400
    assert "audio_track_id" in res.json()["detail"].lower()
