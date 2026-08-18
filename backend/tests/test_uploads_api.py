"""Sending a video in pieces, over HTTP.

The contract a browser drives: begin a transfer, append chunks in order, ask
where the server got to when picking up after a reload, and give up cleanly.
"""

import hashlib

import pytest

from app.config import settings
from app.db_models import Project
from app.services.upload_session import CHUNK_SIZE, staged_path


async def _project(db, name="Uploads"):
    project = Project(user_id="user-1", name=name)
    db.add(project)
    await db.flush()
    await db.commit()
    return project.id


async def _begin(client, project_id, *, size, filename="sermon.mp4"):
    return await client.post(
        "/api/uploads",
        json={"project_id": project_id, "filename": filename, "size_bytes": size},
    )


@pytest.mark.asyncio
async def test_beginning_an_upload_says_how_big_a_piece_to_send(user_client, db):
    """The client is told the chunk size rather than knowing it, so changing it
    needs no new frontend build."""
    res = await _begin(user_client, await _project(db), size=1_000)

    assert res.status_code == 201
    body = res.json()
    assert body["received_bytes"] == 0
    assert body["size_bytes"] == 1_000
    assert body["chunk_size"] == CHUNK_SIZE
    assert body["upload_id"]


@pytest.mark.asyncio
async def test_a_video_sent_in_pieces_arrives_whole(user_client, db):
    payload = bytes(range(256)) * 400
    upload_id = (await _begin(user_client, await _project(db), size=len(payload))).json()["upload_id"]

    offset = 0
    while offset < len(payload):
        piece = payload[offset : offset + 4096]
        res = await user_client.put(
            f"/api/uploads/{upload_id}?offset={offset}", content=piece
        )
        assert res.status_code == 200
        offset = res.json()["received_bytes"]

    assert offset == len(payload)
    assert staged_path(upload_id).read_bytes() == payload


@pytest.mark.asyncio
async def test_asking_where_the_server_got_to(user_client, db):
    """The probe that makes resuming after a reload possible: the browser
    cannot remember how far it got, and the server can."""
    upload_id = (await _begin(user_client, await _project(db), size=500)).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"a" * 120)

    res = await user_client.get(f"/api/uploads/{upload_id}")

    assert res.status_code == 200
    assert res.json()["received_bytes"] == 120
    assert res.json()["size_bytes"] == 500
    assert res.json()["filename"] == "sermon.mp4"


@pytest.mark.asyncio
async def test_a_chunk_at_the_wrong_offset_is_told_where_to_carry_on(user_client, db):
    upload_id = (await _begin(user_client, await _project(db), size=500)).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"b" * 100)

    res = await user_client.put(f"/api/uploads/{upload_id}?offset=400", content=b"b" * 10)

    assert res.status_code == 409
    # The true offset travels with the refusal, so one round trip re-syncs.
    assert res.json()["received_bytes"] == 100


@pytest.mark.asyncio
async def test_a_video_larger_than_the_limit_is_refused_before_a_byte_is_sent(
    user_client, db, monkeypatch
):
    monkeypatch.setattr(settings, "upload_max_size_mb", 1)

    res = await _begin(user_client, await _project(db), size=5 * 1024 * 1024)

    assert res.status_code == 413
    assert "MB limit" in res.json()["detail"]


@pytest.mark.asyncio
async def test_giving_up_takes_the_staged_bytes_with_it(user_client, db):
    upload_id = (await _begin(user_client, await _project(db), size=500)).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"c" * 50)

    res = await user_client.delete(f"/api/uploads/{upload_id}")

    assert res.status_code == 204
    assert not staged_path(upload_id).exists()
    assert (await user_client.get(f"/api/uploads/{upload_id}")).status_code == 404


@pytest.mark.asyncio
async def test_an_upload_is_nobody_elses_business(user_client, other_user_client, db):
    """A half-transferred file is not a shared artifact. It becomes one when a
    job exists; until then it belongs to whoever began it."""
    upload_id = (await _begin(user_client, await _project(db), size=500)).json()["upload_id"]

    assert (await other_user_client.get(f"/api/uploads/{upload_id}")).status_code == 404
    assert (
        await other_user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"x")
    ).status_code == 404
    assert (await other_user_client.delete(f"/api/uploads/{upload_id}")).status_code == 404
    # And nothing of theirs landed in it.
    assert not staged_path(upload_id).exists()


@pytest.mark.asyncio
async def test_an_unknown_upload_is_not_confirmed_to_exist(user_client):
    assert (await user_client.get("/api/uploads/no-such-id")).status_code == 404


@pytest.mark.asyncio
async def test_uploading_needs_an_account(anon_client, db):
    res = await _begin(anon_client, await _project(db), size=100)

    assert res.status_code in (401, 403)


@pytest.mark.asyncio
async def test_an_upload_must_name_a_project_you_can_write_to(user_client):
    res = await user_client.post(
        "/api/uploads",
        json={"project_id": "not-a-project", "filename": "x.mp4", "size_bytes": 10},
    )

    assert res.status_code == 404


@pytest.mark.asyncio
async def test_a_chunked_upload_becomes_a_job_with_the_key_of_its_bytes(user_client, db):
    """End to end: the thing all of this exists for."""
    payload = bytes(range(256)) * 300
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=len(payload))).json()["upload_id"]
    offset = 0
    while offset < len(payload):
        res = await user_client.put(
            f"/api/uploads/{upload_id}?offset={offset}", content=payload[offset : offset + 8192]
        )
        offset = res.json()["received_bytes"]

    res = await user_client.post(
        "/api/jobs", data={"project_id": project_id, "upload_id": upload_id}
    )

    assert res.status_code == 200, res.text
    job_id = res.json()["job_id"]

    from sqlalchemy import select

    from app.db_models import JobRecord

    job = (
        await db.execute(select(JobRecord).where(JobRecord.id == job_id))
    ).scalar_one()
    assert job.source_key == f"sha256:{hashlib.sha256(payload).hexdigest()}"
    assert job.source_type == "upload"
    assert job.source_filename == "sermon.mp4"
    # Where the pipeline looks, and it refuses to fetch anything for an upload.
    assert (settings.data_dir / "jobs" / job_id / "source.mp4").read_bytes() == payload
    # The staging area is left clean.
    assert not staged_path(upload_id).exists()


@pytest.mark.asyncio
async def test_an_upload_can_only_become_one_job(user_client, db):
    payload = b"once" * 100
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=len(payload))).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=payload)
    await user_client.post("/api/jobs", data={"project_id": project_id, "upload_id": upload_id})

    res = await user_client.post(
        "/api/jobs", data={"project_id": project_id, "upload_id": upload_id}
    )

    assert res.status_code == 400


@pytest.mark.asyncio
async def test_an_unfinished_upload_cannot_become_a_job(user_client, db):
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=500)).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"d" * 100)

    res = await user_client.post(
        "/api/jobs", data={"project_id": project_id, "upload_id": upload_id}
    )

    assert res.status_code == 400
    # Still resumable: a rejected job creation must not throw the bytes away.
    assert staged_path(upload_id).stat().st_size == 100


@pytest.mark.asyncio
async def test_a_rejected_job_leaves_no_orphan_directory(user_client, db):
    """The job's directory is made only once the bytes are safely in hand, so a
    refusal cannot leave one behind with no row pointing at it."""
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=500)).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=b"e" * 100)
    before = set((settings.data_dir / "jobs").glob("*"))

    await user_client.post("/api/jobs", data={"project_id": project_id, "upload_id": upload_id})

    assert set((settings.data_dir / "jobs").glob("*")) == before


@pytest.mark.asyncio
async def test_a_failure_after_claiming_leaves_the_upload_resumable(
    user_client, db, monkeypatch
):
    """The staged file must not move until the job is durable.

    `get_db` commits at the end of the request and rolls back on any
    exception, so a `db.delete` that has only been flushed comes back. A
    rename does not: the filesystem knows nothing about the transaction. Move
    the bytes first and a rollback leaves a session row insisting the upload is
    resumable while its bytes sit somewhere else entirely, under a job that was
    never created and which nothing sweeps.
    """
    from app.routes import jobs as jobs_route

    payload = b"survives" * 50
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=len(payload))).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=payload)

    def _boom(*args, **kwargs):
        raise RuntimeError("anything at all, after the claim")

    monkeypatch.setattr(jobs_route, "create_job", _boom)

    with pytest.raises(RuntimeError):
        await user_client.post(
            "/api/jobs", data={"project_id": project_id, "upload_id": upload_id}
        )

    # The session is still there, and so are its bytes, exactly as they were.
    state = await user_client.get(f"/api/uploads/{upload_id}")
    assert state.status_code == 200
    assert state.json()["received_bytes"] == len(payload)
    assert staged_path(upload_id).read_bytes() == payload


@pytest.mark.asyncio
async def test_a_job_cannot_name_two_different_videos(user_client, db):
    """A link and an upload are two different videos, and the request has to
    say which. Taking the link and ignoring the upload would leave the bytes
    unclaimed; the reverse would fetch a video nobody asked for.
    """
    payload = b"both" * 50
    project_id = await _project(db)
    upload_id = (await _begin(user_client, project_id, size=len(payload))).json()["upload_id"]
    await user_client.put(f"/api/uploads/{upload_id}?offset=0", content=payload)
    before = set((settings.data_dir / "jobs").glob("*"))

    res = await user_client.post(
        "/api/jobs",
        data={
            "project_id": project_id,
            "upload_id": upload_id,
            "youtube_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        },
    )

    assert res.status_code == 400
    # Nothing half-made: no job row committed and left with no run behind it,
    # and the upload is still there to be used properly.
    assert set((settings.data_dir / "jobs").glob("*")) == before
    assert (await user_client.get(f"/api/uploads/{upload_id}")).json()["received_bytes"] == len(payload)
