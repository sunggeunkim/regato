"""Route × S3-mode integration tests.

These tests run the FastAPI routes end-to-end under STORAGE_BACKEND=s3 with a
moto-backed S3 bucket, verifying that the boto3 path used in production
actually puts bytes at the right key, streams them back, and removes them on
delete. The rest of the test suite runs under STORAGE_BACKEND=local where
storage is no-op — these tests fill that gap so the manual S3 smoke check in
the original PR description is no longer the only protection against a
regression in the live storage path.
"""
import boto3
import pytest
from moto import mock_aws

from app.config import settings
from app.db_models import JobRecord, Project


TEST_BUCKET = "s3-integration-bucket"


@pytest.fixture
def s3_mode(monkeypatch):
    """Run the test under STORAGE_BACKEND=s3 with a moto-backed bucket.

    Yields a direct boto3 client wired against the mock so tests can verify
    object-store side effects (list, get, head) without going through the
    StorageBackend interface — they're verifying the route correctly drove
    the backend, not the backend itself."""
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", TEST_BUCKET)
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_access_key", "test-access")
    monkeypatch.setattr(settings, "s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "s3_endpoint_url", "")

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=TEST_BUCKET)
        yield client


def _list_keys(client, prefix):
    resp = client.list_objects_v2(Bucket=TEST_BUCKET, Prefix=prefix)
    return [obj["Key"] for obj in resp.get("Contents", [])]


@pytest.mark.asyncio
async def test_watermark_upload_puts_bytes_in_s3(s3_mode, user_client, db):
    project = Project(id="s3-wm-1", user_id="user-1", name="S3 WM Test")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/projects/s3-wm-1/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("logo.png", b"watermark-image-bytes", "image/png")},
    )

    assert res.status_code == 200
    keys = _list_keys(s3_mode, "projects/s3-wm-1/watermarks/")
    assert len(keys) == 1
    body = s3_mode.get_object(Bucket=TEST_BUCKET, Key=keys[0])["Body"].read()
    assert body == b"watermark-image-bytes"


@pytest.mark.asyncio
async def test_watermark_stream_under_s3_serves_remote_bytes(s3_mode, user_client, db):
    """Streaming a watermark in s3 mode must return bytes from S3 (not a local
    FileResponse fallback). The local file at data_dir DOES exist after upload
    — the route is supposed to prefer the stream() result over the local file."""
    project = Project(id="s3-wm-2", user_id="user-1", name="S3 WM Stream")
    db.add(project)
    await db.commit()

    upload = await user_client.post(
        "/api/projects/s3-wm-2/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("mark.png", b"streamed-watermark-bytes", "image/png")},
    )
    wm_id = upload.json()["id"]

    # Overwrite the local copy so we can prove we're reading from S3.
    # If the route incorrectly falls through to FileResponse, the test would
    # observe the tampered bytes; if it correctly uses the s3 stream(), it
    # observes the original.
    keys = _list_keys(s3_mode, "projects/s3-wm-2/watermarks/")
    filename = keys[0].split("/")[-1]
    local_path = settings.data_dir / "projects" / "s3-wm-2" / "watermarks" / filename
    local_path.write_bytes(b"TAMPERED-LOCAL-BYTES")

    res = await user_client.get(f"/api/watermarks/{wm_id}/file")

    assert res.status_code == 200
    assert res.content == b"streamed-watermark-bytes"


@pytest.mark.asyncio
async def test_watermark_delete_removes_key_from_s3(s3_mode, user_client, db):
    project = Project(id="s3-wm-3", user_id="user-1", name="S3 WM Delete")
    db.add(project)
    await db.commit()

    upload = await user_client.post(
        "/api/projects/s3-wm-3/watermark",
        data={"position": "bottom-right", "opacity": "0.5"},
        files={"file": ("delete-me.png", b"bytes", "image/png")},
    )
    wm_id = upload.json()["id"]
    assert _list_keys(s3_mode, "projects/s3-wm-3/watermarks/")

    res = await user_client.delete(f"/api/watermarks/{wm_id}")

    assert res.status_code == 200
    assert _list_keys(s3_mode, "projects/s3-wm-3/watermarks/") == []


@pytest.mark.asyncio
async def test_audio_upload_stream_delete_round_trip_under_s3(s3_mode, user_client, db):
    project = Project(id="s3-au-1", user_id="user-1", name="S3 Audio Test")
    db.add(project)
    await db.commit()

    upload = await user_client.post(
        "/api/projects/s3-au-1/audio",
        files={"file": ("track.mp3", b"audio-bytes", "audio/mpeg")},
    )
    assert upload.status_code == 200
    audio_id = upload.json()["id"]

    keys = _list_keys(s3_mode, "projects/s3-au-1/audio/")
    assert len(keys) == 1
    body = s3_mode.get_object(Bucket=TEST_BUCKET, Key=keys[0])["Body"].read()
    assert body == b"audio-bytes"

    # Tamper with the local file to prove the stream came from S3.
    filename = keys[0].split("/")[-1]
    local_path = settings.data_dir / "projects" / "s3-au-1" / "audio" / filename
    local_path.write_bytes(b"TAMPERED")

    stream = await user_client.get(f"/api/audio/{audio_id}/file")
    assert stream.status_code == 200
    assert stream.content == b"audio-bytes"

    delete = await user_client.delete(f"/api/audio/{audio_id}")
    assert delete.status_code == 200
    assert _list_keys(s3_mode, "projects/s3-au-1/audio/") == []


@pytest.mark.asyncio
async def test_overlay_upload_stream_delete_round_trip_under_s3(s3_mode, user_client, db):
    project = Project(id="s3-ov-1", user_id="user-1", name="S3 Overlay Test")
    db.add(project)
    await db.commit()

    upload = await user_client.post(
        "/api/projects/s3-ov-1/overlays",
        data={"overlay_type": "intro", "duration": "3.0"},
        files={"file": ("intro.png", b"overlay-bytes", "image/png")},
    )
    assert upload.status_code == 200
    overlay_id = upload.json()["id"]

    keys = _list_keys(s3_mode, "projects/s3-ov-1/overlays/")
    assert len(keys) == 1
    assert s3_mode.get_object(Bucket=TEST_BUCKET, Key=keys[0])["Body"].read() == b"overlay-bytes"

    filename = keys[0].split("/")[-1]
    local_path = settings.data_dir / "projects" / "s3-ov-1" / "overlays" / filename
    local_path.write_bytes(b"TAMPERED")

    stream = await user_client.get(f"/api/overlays/{overlay_id}/file")
    assert stream.status_code == 200
    assert stream.content == b"overlay-bytes"

    delete = await user_client.delete(f"/api/overlays/{overlay_id}")
    assert delete.status_code == 200
    assert _list_keys(s3_mode, "projects/s3-ov-1/overlays/") == []


@pytest.mark.asyncio
async def test_source_video_streamed_from_s3_when_only_in_bucket(s3_mode, user_client, db):
    """The source-video route must serve bytes from S3 when the local file is
    absent. This proves the s3 stream() path is reached (not the local-file
    fallback) for a job whose source.mp4 only exists in the object store."""
    project = Project(id="s3-job-proj-1", user_id="user-1", name="S3 Job Stream")
    db.add(project)
    job = JobRecord(
        id="s3-job-1",
        user_id="user-1",
        project_id="s3-job-proj-1",
        status="complete",
        source_type="file",
        source_filename="src.mp4",
        title="t",
    )
    db.add(job)
    await db.commit()

    s3_mode.put_object(
        Bucket=TEST_BUCKET,
        Key="jobs/s3-job-1/source.mp4",
        Body=b"source-video-bytes",
        ContentType="video/mp4",
    )

    res = await user_client.get("/api/jobs/s3-job-1/source-video")

    assert res.status_code == 200
    assert res.content == b"source-video-bytes"


@pytest.mark.asyncio
async def test_delete_job_wipes_s3_prefix(s3_mode, user_client, db):
    """Deleting a job must clear every object under its prefix, not just the
    source video. Seeds source + transcript + a clip and verifies all are
    gone after delete."""
    project = Project(id="s3-job-proj-2", user_id="user-1", name="S3 Job Delete")
    db.add(project)
    job = JobRecord(
        id="s3-job-2",
        user_id="user-1",
        project_id="s3-job-proj-2",
        status="complete",
        source_type="file",
        source_filename="src.mp4",
        title="t",
    )
    db.add(job)
    await db.commit()

    for key in [
        "jobs/s3-job-2/source.mp4",
        "jobs/s3-job-2/transcript.json",
        "jobs/s3-job-2/clips/clip_001.mp4",
        "jobs/s3-job-2/clips/clip_001_cropped.mp4",
    ]:
        s3_mode.put_object(Bucket=TEST_BUCKET, Key=key, Body=b"x")
    # And a sibling job key that MUST survive.
    s3_mode.put_object(Bucket=TEST_BUCKET, Key="jobs/other-job/source.mp4", Body=b"y")

    res = await user_client.delete("/api/jobs/s3-job-2")

    assert res.status_code == 200
    assert _list_keys(s3_mode, "jobs/s3-job-2/") == []
    assert _list_keys(s3_mode, "jobs/other-job/") == ["jobs/other-job/source.mp4"]
