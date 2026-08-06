import asyncio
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


async def _asgi_get(path, cookies):
    """Call the app directly and keep every ASGI message it sends back."""
    from app.main import app

    cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"cookie", cookie.encode())],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    }

    sent = []
    finished = asyncio.Event()
    delivered = False

    async def receive():
        # One request body, then nothing until the response is done. A
        # StreamingResponse watches this channel for a client disconnect, so
        # answering it in a tight loop would spin forever.
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await finished.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            finished.set()

    await app(scope, receive, send)
    return sent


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
async def test_batch_download_streams_instead_of_buffering(user_client, db):
    """The archive reaches the client as it is built, not after.

    Every export in it is a video, so a job's worth of them is measured in
    hundreds of megabytes; built into a BytesIO first, that is the peak the
    server holds and the wait before the download appears to start. Big files
    here so the body cannot arrive as one piece by accident.
    """
    await _create_job_with_clips(db, job_id="batch-job-stream")
    clips_dir = settings.data_dir / "jobs" / "batch-job-stream" / "clips"
    for path in clips_dir.glob("*.mp4"):
        path.write_bytes(b"v" * (2 * 1024 * 1024))

    # Driven as raw ASGI rather than through user_client, because httpx's
    # ASGITransport joins every body message into one before handing it back -
    # the one thing this test needs to see is exactly what it hides.
    sent = await _asgi_get(
        "/api/jobs/batch-job-stream/download", user_client.cookies
    )

    assert sent[0]["status"] == 200
    bodies = [
        m["body"] for m in sent[1:] if m["type"] == "http.response.body" and m.get("body")
    ]
    assert len(bodies) > 1
    archive = zipfile.ZipFile(io.BytesIO(b"".join(bodies)))
    assert archive.testzip() is None
    assert len(archive.namelist()) == 4
    assert all(info.file_size == 2 * 1024 * 1024 for info in archive.infolist())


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


@pytest.mark.asyncio
async def test_an_export_whose_file_is_gone_is_skipped_without_spoiling_the_archive(
    user_client, db
):
    """The edge case streaming introduces, rather than one it inherits.

    An export row can name a file the store no longer holds - a half-finished
    render, a file swept by hand. The route skips it, which it always did. What
    changed is *when*: the archive is now written as the client receives it, so
    a skip that got as far as opening an entry would leave a header with no
    body behind it and the whole download would be a corrupt zip rather than a
    short one.

    So the test is not that the file is absent from the listing. It is that
    what comes back still opens, and still carries every export that is really
    there.
    """
    await _create_job_with_clips(db, job_id="batch-job-missing")
    clips_dir = settings.data_dir / "jobs" / "batch-job-missing" / "clips"
    gone = clips_dir / "clip_000_instagram.mp4"
    survivors = sorted(p.name for p in clips_dir.iterdir() if p.name != gone.name)
    gone.unlink()

    res = await user_client.get("/api/jobs/batch-job-missing/download")

    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        assert archive.testzip() is None, "the archive is corrupt, not merely short"
        assert len(archive.namelist()) == len(survivors)
        for entry in archive.infolist():
            assert archive.read(entry.filename) == b"fake-mp4-data"


@pytest.mark.asyncio
async def test_a_job_whose_exports_have_all_vanished_still_answers_a_valid_zip(db, user_client):
    """The whole of the above, which is a different path: nothing is ever
    yielded, so the archive is only its own central directory. A generator that
    produced no entries used to be impossible to get wrong; streaming makes it
    the case where the closing bytes are all there is."""
    await _create_job_with_clips(db, job_id="batch-job-all-gone")
    clips_dir = settings.data_dir / "jobs" / "batch-job-all-gone" / "clips"
    for path in list(clips_dir.iterdir()):
        path.unlink()

    res = await user_client.get("/api/jobs/batch-job-all-gone/download")

    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as archive:
        assert archive.namelist() == []
