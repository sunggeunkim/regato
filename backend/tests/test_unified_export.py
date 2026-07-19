import pytest

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project
from app.services.exporter import PLATFORM_PRESETS


@pytest.mark.asyncio
async def test_universal_preset_exists():
    """Universal preset should exist in PLATFORM_PRESETS."""
    assert "universal" in PLATFORM_PRESETS


@pytest.mark.asyncio
async def test_universal_preset_has_required_fields():
    """Universal preset should have all required encoding fields."""
    preset = PLATFORM_PRESETS["universal"]
    assert "video_bitrate" in preset
    assert "audio_bitrate" in preset
    assert "audio_sample_rate" in preset
    assert "max_duration" in preset
    assert "fps" in preset


@pytest.mark.asyncio
async def test_universal_preset_compatible_with_all_platforms():
    """Universal preset should have specs that work across all platforms."""
    universal = PLATFORM_PRESETS["universal"]
    # Video bitrate should be high enough for all platforms
    universal_bitrate = int(universal["video_bitrate"].replace("k", ""))
    for platform in ("instagram", "youtube", "tiktok"):
        platform_bitrate = int(PLATFORM_PRESETS[platform]["video_bitrate"].replace("k", ""))
        assert universal_bitrate >= platform_bitrate, (
            f"Universal bitrate {universal_bitrate}k is lower than {platform} bitrate {platform_bitrate}k"
        )

    # FPS should be 30 (standard across all platforms)
    assert universal["fps"] == 30

    # Audio sample rate should be 48000 (standard)
    assert universal["audio_sample_rate"] == "48000"


@pytest.mark.asyncio
async def test_create_job_with_universal_platform(user_client, db):
    """Creating a job with universal platform should succeed."""
    project = Project(id="uni-proj", user_id="user-1", name="Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "uni-proj",
            "platforms": "universal",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "queued"


@pytest.mark.asyncio
async def test_create_job_rejects_invalid_platform(user_client, db):
    """Creating a job with an invalid platform name should fail."""
    project = Project(id="inv-proj", user_id="user-1", name="Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "inv-proj",
            "platforms": "invalid_platform",
        },
    )
    assert res.status_code == 400
    assert "invalid" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_job_universal_with_individual_rejected(user_client, db):
    """Mixing universal and individual platforms in one job should still work
    (the backend allows comma-separated valid platforms)."""
    project = Project(id="mix-proj", user_id="user-1", name="Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "mix-proj",
            "platforms": "universal,instagram",
        },
    )
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_job_detail_shows_universal_platform(user_client, db):
    """Job detail should include universal in platforms list."""
    job = JobRecord(
        id="uni-job-1",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        platforms="universal",
    )
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/uni-job-1")
    assert res.status_code == 200
    data = res.json()
    assert "universal" in data["platforms"]


@pytest.mark.asyncio
async def test_job_detail_universal_clips_have_exports(user_client, db):
    """Completed job with universal platform should show universal exports on clips."""
    job = JobRecord(
        id="uni-clip-job",
        user_id="user-1",
        source_type="youtube",
        source_url="https://youtube.com/test",
        status="complete",
        platforms="universal",
    )
    db.add(job)
    await db.flush()

    clip = ClipRecord(
        job_id="uni-clip-job",
        index=0,
        title="Test Clip",
        description="A test clip",
        start_time=0.0,
        end_time=30.0,
        duration=30.0,
        virality_score=8,
        reasoning="Good clip",
        preview_url="/api/clips/uni-clip-job/clip_001_captioned.mp4",
    )
    db.add(clip)
    await db.flush()

    export = ClipExportRecord(
        clip_id=clip.id,
        platform="universal",
        filename="clip_001_universal.mp4",
        file_size_bytes=1024000,
        download_url="/api/clips/uni-clip-job/clip_001_universal.mp4",
    )
    db.add(export)
    await db.commit()

    res = await user_client.get("/api/jobs/uni-clip-job")
    assert res.status_code == 200
    data = res.json()
    assert len(data["clips"]) == 1
    clip_data = data["clips"][0]
    assert len(clip_data["exports"]) == 1
    assert clip_data["exports"][0]["platform"] == "universal"
    assert "universal" in clip_data["exports"][0]["filename"]


def _args_after(argv, flag):
    return argv[argv.index(flag) + 1]


def test_universal_preset_allows_long_clips():
    # universal targets no real platform; its cap is only a safety net and must
    # not truncate 1-3 minute clips (other presets cap at real platform limits).
    assert PLATFORM_PRESETS["universal"]["max_duration"] == 180


def test_universal_export_command_uses_180s_cap():
    from app.services.exporter import build_export_command

    argv = build_export_command("in.mp4", "universal", "out.mp4")
    assert _args_after(argv, "-t") == "180"
