import io
import zipfile

import pytest

from app.db_models import ClipExportRecord, ClipRecord, JobRecord
from app.config import settings


async def _create_job_with_clips(db, job_id="batch-job-1", user_id="user-1"):
    """Create a job with 2 clips, each having 2 platform exports, and write dummy files."""
    job = JobRecord(id=job_id, user_id=user_id, source_type="youtube", status="complete", title="Test Video")
    db.add(job)
    await db.flush()

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    for i in range(2):
        clip = ClipRecord(
            id=f"clip-{job_id}-{i}",
            job_id=job_id,
            index=i,
            title=f"Clip {i}",
            description=f"Description {i}",
            start_time=i * 30.0,
            end_time=(i + 1) * 30.0,
            duration=30.0,
            virality_score=8,
            reasoning="Good",
            preview_url=f"/api/clips/{job_id}/clip_{i:03d}_captioned.mp4",
        )
        db.add(clip)
        await db.flush()

        for platform in ("instagram", "youtube"):
            filename = f"clip_{i:03d}_{platform}.mp4"
            export = ClipExportRecord(
                id=f"export-{job_id}-{i}-{platform}",
                clip_id=clip.id,
                platform=platform,
                filename=filename,
                file_size_bytes=1024,
                download_url=f"/api/clips/{job_id}/{filename}",
            )
            db.add(export)
            # Write dummy file
            (clips_dir / filename).write_bytes(b"fake-mp4-data")

    await db.commit()


@pytest.mark.asyncio
async def test_batch_download_all(user_client, db):
    await _create_job_with_clips(db)

    res = await user_client.get("/api/jobs/batch-job-1/download")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"

    zf = zipfile.ZipFile(io.BytesIO(res.content))
    names = zf.namelist()
    # 2 clips x 2 platforms = 4 files
    assert len(names) == 4


@pytest.mark.asyncio
async def test_batch_download_filter_platform(user_client, db):
    await _create_job_with_clips(db, job_id="batch-job-2")

    res = await user_client.get("/api/jobs/batch-job-2/download?platforms=instagram")
    assert res.status_code == 200

    zf = zipfile.ZipFile(io.BytesIO(res.content))
    names = zf.namelist()
    # 2 clips, only instagram = 2 files
    assert len(names) == 2
    assert all("instagram" in n for n in names)


@pytest.mark.asyncio
async def test_batch_download_filter_clip_indices(user_client, db):
    await _create_job_with_clips(db, job_id="batch-job-3")

    res = await user_client.get("/api/jobs/batch-job-3/download?clip_indices=0")
    assert res.status_code == 200

    zf = zipfile.ZipFile(io.BytesIO(res.content))
    names = zf.namelist()
    # Only clip 0, both platforms = 2 files
    assert len(names) == 2


@pytest.mark.asyncio
async def test_batch_download_empty_result(user_client, db):
    await _create_job_with_clips(db, job_id="batch-job-4")

    # Request a clip index that doesn't exist
    res = await user_client.get("/api/jobs/batch-job-4/download?clip_indices=99")
    assert res.status_code == 200

    zf = zipfile.ZipFile(io.BytesIO(res.content))
    assert len(zf.namelist()) == 0


@pytest.mark.asyncio
async def test_batch_download_auth_required(anon_client):
    res = await anon_client.get("/api/jobs/any/download")
    assert res.status_code == 401


@pytest.mark.asyncio
async def test_batch_download_not_owned(user_client, db):
    await _create_job_with_clips(db, job_id="batch-job-5", user_id="other-user")

    res = await user_client.get("/api/jobs/batch-job-5/download")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_batch_download_invalid_clip_indices(user_client, db):
    await _create_job_with_clips(db, job_id="batch-job-6")

    res = await user_client.get("/api/jobs/batch-job-6/download?clip_indices=abc")
    assert res.status_code == 400
