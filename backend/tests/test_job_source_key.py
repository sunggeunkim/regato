"""Every way of creating a job records which video the job is about.

The source key is what later work uses to recognise two jobs as being about the
same video. A path that forgets to set it produces a job that silently takes
part in none of that, with nothing to show anything went wrong - so each
creation path is covered here.
"""

import hashlib

import pytest

from app.config import settings
from app.db_models import JobRecord, Project


async def _project(client, name="Source keys") -> str:
    res = await client.post("/api/projects", json={"name": name})
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


async def _source_key(db, job_id) -> str | None:
    job = await db.get(JobRecord, job_id)
    assert job is not None, f"no job {job_id}"
    await db.refresh(job)
    return job.source_key


@pytest.mark.asyncio
async def test_a_job_from_a_youtube_url_records_the_video_it_is_about(user_client, db):
    project_id = await _project(user_client)

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://youtu.be/dQw4w9WgXcQ?t=30",
        "project_id": project_id,
    })
    assert res.status_code == 200, res.text

    assert await _source_key(db, res.json()["job_id"]) == "youtube:dQw4w9WgXcQ"


@pytest.mark.asyncio
async def test_an_uploaded_job_records_the_digest_of_the_bytes_received(user_client, db):
    project_id = await _project(user_client)
    # Bigger than the 1 MB chunk the route reads in, so the digest has to be
    # built across several chunks rather than from one lump.
    payload = bytes(range(256)) * 12_000

    res = await user_client.post(
        "/api/jobs",
        data={"project_id": project_id},
        files={"file": ("holiday.mp4", payload, "video/mp4")},
    )
    assert res.status_code == 200, res.text

    expected = f"sha256:{hashlib.sha256(payload).hexdigest()}"
    assert await _source_key(db, res.json()["job_id"]) == expected


@pytest.mark.asyncio
async def test_the_upload_is_hashed_as_it_streams_past_not_read_back_afterwards(
    user_client, db, monkeypatch
):
    """A source video can be gigabytes. It goes past once, in chunks, on its
    way to disk - so it is hashed there. Reading it back afterwards to hash it
    would double the I/O of every upload, which is why this pins the chunks
    rather than only the answer."""
    from app.routes import jobs as jobs_route

    fed: list[int] = []
    real_digest = jobs_route.SourceDigest

    class SpyDigest(real_digest):
        def update(self, chunk: bytes) -> None:
            fed.append(len(chunk))
            super().update(chunk)

    monkeypatch.setattr(jobs_route, "SourceDigest", SpyDigest)

    project_id = await _project(user_client, "Streaming")
    payload = bytes(range(256)) * 12_000  # ~3 MB, several chunks

    res = await user_client.post(
        "/api/jobs",
        data={"project_id": project_id},
        files={"file": ("big.mp4", payload, "video/mp4")},
    )
    assert res.status_code == 200, res.text

    assert len(fed) > 1, "the file was hashed in one lump, not as it streamed"
    assert sum(fed) == len(payload)


@pytest.mark.asyncio
async def test_two_uploads_of_the_same_bytes_are_the_same_video(user_client, db):
    project_id = await _project(user_client)
    payload = b"the same video, sent twice under different names"

    keys = []
    for filename in ("first.mp4", "second.mp4"):
        res = await user_client.post(
            "/api/jobs",
            data={"project_id": project_id},
            files={"file": (filename, payload, "video/mp4")},
        )
        assert res.status_code == 200, res.text
        keys.append(await _source_key(db, res.json()["job_id"]))

    assert keys[0] == keys[1]


@pytest.mark.asyncio
async def test_every_job_in_a_batch_records_its_own_video(user_client, db):
    project_id = await _project(user_client, "Batch")

    res = await user_client.post("/api/jobs/batch", json={
        "project_id": project_id,
        "urls": [
            "https://www.youtube.com/watch?v=firstvideoo&list=PL1",
            "https://youtu.be/secondvideo",
        ],
    })
    assert res.status_code == 200, res.text

    job_ids = res.json()["job_ids"]
    keys = [await _source_key(db, job_id) for job_id in job_ids]
    assert keys == ["youtube:firstvideoo", "youtube:secondvideo"]


@pytest.mark.asyncio
async def test_both_legs_of_an_ab_test_record_the_one_video_under_test(user_client, db):
    project_id = await _project(user_client, "AB")
    prompt_version_ids = []
    for prompt in ("Find the funny bits", "Find the useful bits"):
        res = await user_client.post(f"/api/projects/{project_id}/prompts", json={
            "system_prompt": prompt,
        })
        assert res.status_code in (200, 201), res.text
        prompt_version_ids.append(res.json()["id"])

    res = await user_client.post("/api/jobs/ab-test", json={
        "source": "https://www.youtube.com/watch?v=abtestvideo&t=90",
        "prompt_version_ids": prompt_version_ids,
        "project_id": project_id,
    })
    assert res.status_code == 200, res.text

    keys = [await _source_key(db, job_id) for job_id in res.json()["job_ids"]]
    assert keys == ["youtube:abtestvideo", "youtube:abtestvideo"]


async def _job_to_retry(db, job_id, **fields) -> None:
    project = Project(id=f"{job_id}-proj", user_id="user-1", name=job_id)
    db.add(project)
    await db.flush()
    db.add(JobRecord(
        id=job_id,
        user_id="user-1",
        project_id=project.id,
        status="complete",
        title="Original",
        **fields,
    ))
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"the original upload")


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_keeps_the_same_video(user_client, db):
    # A retry is a fresh run over the same video, so it is about the same video
    # - and for an upload that is the only way to know: the bytes are never
    # hashed again.
    await _job_to_retry(
        db, "retry-upload", source_type="upload", source_filename="talk.mp4",
        source_key="sha256:abc123",
    )

    res = await user_client.post(
        "/api/jobs/retry-upload/retry-with-prompt",
        json={"system_prompt": "Find the best bits"},
    )
    assert res.status_code == 200, res.text

    assert await _source_key(db, res.json()["job_id"]) == "sha256:abc123"


@pytest.mark.asyncio
async def test_retrying_a_job_from_before_the_key_existed_works_it_out_from_the_url(
    user_client, db
):
    # A job created before source keys were recorded has none. When the source
    # is a link, the key is still there for the reading, so the retry gets one.
    await _job_to_retry(
        db, "retry-legacy", source_type="youtube",
        source_url="https://www.youtube.com/watch?v=legacyvideo",
        source_key=None,
    )

    res = await user_client.post(
        "/api/jobs/retry-legacy/retry-with-prompt",
        json={"system_prompt": "Find the best bits"},
    )
    assert res.status_code == 200, res.text

    assert await _source_key(db, res.json()["job_id"]) == "youtube:legacyvideo"


@pytest.mark.asyncio
async def test_a_plain_retry_reruns_the_same_job_and_leaves_its_key_alone(
    user_client, db
):
    # A plain retry runs the same job again in place. There is no new record,
    # so there is no key to work out - and none to change either.
    await _job_to_retry(
        db, "retry-plain", source_type="youtube",
        source_url="https://www.youtube.com/watch?v=plainvideoo",
        source_key="youtube:plainvideoo",
    )

    res = await user_client.post("/api/jobs/retry-plain/retry")
    assert res.status_code == 200, res.text
    assert res.json()["job_id"] == "retry-plain"
    assert res.json()["status"] == "queued"

    assert await _source_key(db, "retry-plain") == "youtube:plainvideoo"


@pytest.mark.asyncio
async def test_a_plain_retry_of_a_job_from_before_the_key_existed_still_runs(
    user_client, db
):
    await _job_to_retry(
        db, "retry-plain-legacy", source_type="youtube",
        source_url="https://www.youtube.com/watch?v=oldvideoooo",
        source_key=None,
    )

    res = await user_client.post("/api/jobs/retry-plain-legacy/retry")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "queued"

    assert await _source_key(db, "retry-plain-legacy") is None
