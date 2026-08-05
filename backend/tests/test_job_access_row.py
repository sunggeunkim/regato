"""What checking "may this person have this file?" is allowed to cost.

Most handlers fetch a job for one reason only: to decide whether the caller may
read it. That decision asks two things of a job - who owns it, and which
project it is in. The fetch used to answer with the whole job graph: every
clip, every export of every clip, the tags, the project, the prompt version,
the creator, and the job's own scene data, which runs to hundreds of kilobytes
on a long video. Six queries and a page of JSON, thrown away before the
response is written, on endpoints that serve a video or a thumbnail.

Two shapes fix it, and these tests pin both:

* a handler holding a job id asks for an *access row* (``get_job_access``) -
  the columns the decision reads and no relationships;
* a handler holding a clip already has the clip's job, because ``get_clip``
  loads it - so it reads ``clip.job`` rather than fetching the job again.

The tests count queries and look at what those queries select, because the
query shape is the reason for the cost.
"""

import json

import pytest
from sqlalchemy import event

from app.db_models import ClipExportRecord, ClipRecord, JobRecord
from app.config import settings


def _scene(index: int) -> dict:
    return {
        "index": index,
        "start_time": index * 4.0,
        "end_time": index * 4.0 + 4.0,
        "duration": 4.0,
        "description": "some words spoken during this scene " * 6,
    }


async def _seed_job(db, job_id: str, *, clips: int = 0, scenes: int = 0, user_id: str = "user-1"):
    job = JobRecord(
        id=job_id,
        user_id=user_id,
        source_type="youtube",
        status="complete",
        title="A job",
        scene_data=json.dumps([_scene(i) for i in range(scenes)]) if scenes else None,
    )
    db.add(job)
    for index in range(clips):
        clip = ClipRecord(
            id=f"{job_id}-clip-{index}",
            job_id=job_id,
            index=index,
            title=f"Clip {index}",
            start_time=index * 30.0,
            end_time=index * 30.0 + 25.0,
            duration=25.0,
            virality_score=7,
        )
        db.add(clip)
        for platform in ("instagram", "youtube", "tiktok"):
            db.add(
                ClipExportRecord(
                    id=f"{job_id}-clip-{index}-{platform}",
                    clip_id=clip.id,
                    platform=platform,
                    filename=f"clip_{index}_{platform}.mp4",
                    file_size_bytes=1234,
                    download_url=f"/api/clips/{job_id}/clip_{index}_{platform}.mp4",
                )
            )
    await db.commit()
    return job


class _Queries:
    """Every SQL statement the app ran inside the ``with`` block."""

    def __init__(self):
        self.statements: list[str] = []

    def __enter__(self):
        from tests.conftest import test_engine

        self._engine = test_engine.sync_engine

        def record(conn, cursor, statement, params, context, executemany):
            self.statements.append(statement)

        self._record = record
        event.listen(self._engine, "before_cursor_execute", record)
        return self

    def __exit__(self, *exc):
        event.remove(self._engine, "before_cursor_execute", self._record)
        return False

    @property
    def job_reads(self) -> list[str]:
        return [s for s in self.statements if "FROM jobs" in s]

    def loads_clips(self) -> bool:
        return any("clips.title" in s or "FROM clip_exports" in s for s in self.statements)

    def reads_scene_data(self) -> bool:
        return any("jobs.scene_data" in s for s in self.statements)


def _write_clip_file(job_id: str, filename: str) -> None:
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / filename).write_bytes(b"not really a video")


@pytest.mark.asyncio
async def test_serving_a_clip_file_does_not_load_the_job(user_client, db):
    """The hottest read in the app: a video player asking for bytes."""
    await _seed_job(db, "served-job", clips=8, scenes=200)
    _write_clip_file("served-job", "clip_0_instagram.mp4")

    with _Queries() as q:
        res = await user_client.get("/api/clips/served-job/clip_0_instagram.mp4")

    assert res.status_code == 200
    assert res.content == b"not really a video"
    assert len(q.job_reads) == 1, q.job_reads
    assert not q.loads_clips(), q.statements
    assert not q.reads_scene_data(), q.job_reads


@pytest.mark.asyncio
async def test_serving_a_scene_thumbnail_does_not_load_the_job(user_client, db):
    """The scene picker fires one of these per cell in the grid."""
    await _seed_job(db, "thumb-job", clips=8, scenes=200)
    scenes_dir = settings.data_dir / "jobs" / "thumb-job" / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    (scenes_dir / "scene_003.jpg").write_bytes(b"jpeg bytes")

    with _Queries() as q:
        res = await user_client.get("/api/jobs/thumb-job/scenes/3/thumbnail")

    assert res.status_code == 200
    assert len(q.job_reads) == 1, q.job_reads
    assert not q.loads_clips(), q.statements
    assert not q.reads_scene_data(), q.job_reads


@pytest.mark.asyncio
async def test_a_clip_endpoint_reads_the_job_the_clip_already_carries(user_client, db):
    """``get_clip`` loads the clip's job; the access check must reuse it."""
    await _seed_job(db, "carried-job", clips=8, scenes=200)
    clips_dir = settings.data_dir / "jobs" / "carried-job" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "jobs" / "carried-job" / "transcript.json").write_text(
        json.dumps({"segments": [{"start": 0.0, "end": 5.0, "text": "hello", "words": []}]})
    )

    with _Queries() as q:
        res = await user_client.get("/api/clips/carried-job-clip-0/transcript")

    assert res.status_code == 200
    # One read of the job, and it is the one the clip's own fetch does.
    assert len(q.job_reads) == 1, q.job_reads
    # And that read leaves the scenes where they are: a clip endpoint wants
    # the job to decide access and to read two settings off, never for the
    # hundreds of kilobytes a scene-mode job's detected scenes come to.
    assert not q.reads_scene_data(), q.job_reads


@pytest.mark.asyncio
async def test_a_clips_job_carries_its_own_columns_and_nothing_else(db):
    """The clip's job is for the decision and two settings - reading on raises."""
    from sqlalchemy.exc import MissingGreenlet

    from app.clip_repository import get_clip

    job = await _seed_job(db, "clip-row-job", clips=1, scenes=5)
    job.platforms = "instagram,tiktok"
    job.caption_style = '{"font_size": 42}'
    await db.commit()
    db.expunge_all()

    clip = await get_clip(db, "clip-row-job-clip-0")

    assert clip is not None
    assert clip.job.id == "clip-row-job"
    assert clip.job.user_id == "user-1"
    assert clip.job.project_id is None
    # The two settings a clip handler reads off its job really are there.
    assert clip.job.platforms == "instagram,tiktok"
    assert clip.job.caption_style == '{"font_size": 42}'
    with pytest.raises(MissingGreenlet):
        clip.job.scene_data
    with pytest.raises(MissingGreenlet):
        clip.job.title
    with pytest.raises(MissingGreenlet):
        clip.job.clips


@pytest.mark.asyncio
async def test_a_batch_of_clips_reads_their_jobs_the_same_way(db):
    """``get_clips`` answers with the rows ``get_clip`` does, in one query."""
    await _seed_job(db, "clip-batch-job", clips=3, scenes=5)
    db.expunge_all()

    with _Queries() as q:
        from app.clip_repository import get_clips

        by_id = await get_clips(
            db, [f"clip-batch-job-clip-{i}" for i in range(3)]
        )

    assert len(by_id) == 3
    assert not q.reads_scene_data(), q.job_reads


@pytest.mark.asyncio
async def test_deleting_clips_does_not_reload_the_job_per_clip(user_client, db):
    """Access-checking a batch used to be a whole job graph per item."""
    await _seed_job(db, "batch-job", clips=6)

    with _Queries() as few:
        res = await user_client.post(
            "/api/clips/delete", json={"clip_ids": ["batch-job-clip-0"]}
        )
    assert res.status_code == 200

    await _seed_job(db, "batch-job-2", clips=6)
    with _Queries() as many:
        res = await user_client.post(
            "/api/clips/delete",
            json={"clip_ids": [f"batch-job-2-clip-{i}" for i in range(5)]},
        )
    assert res.status_code == 200

    # A clip in the batch must not cost its job's whole graph - every *other*
    # clip of that job, and every export of those, fetched to answer a question
    # about one clip. That halved the per-clip cost, from ten statements to
    # five; resolving the batch in one go took the rest (see
    # ``test_batch_clip_endpoints.py``), so the count no longer moves at all.
    assert not any("clips.job_id IN" in s for s in many.statements), many.statements
    per_clip = (len(many.statements) - len(few.statements)) / 4
    assert per_clip == 0, (per_clip, many.statements)


@pytest.mark.asyncio
async def test_tagging_a_job_does_not_read_the_job_itself(user_client, db):
    """Attaching a tag wants the job's tag collection, not the job."""
    from app.db_models import Tag

    await _seed_job(db, "tagged-job", scenes=200)
    db.add(Tag(id="a-tag", user_id="user-1", name="funny", color="#ff0000"))
    await db.commit()

    with _Queries() as q:
        res = await user_client.post(
            "/api/jobs/tagged-job/tags", json={"tag_id": "a-tag"}
        )
    assert res.status_code == 200
    assert not q.reads_scene_data(), q.job_reads

    with _Queries() as q:
        res = await user_client.delete("/api/jobs/tagged-job/tags/a-tag")
    assert res.status_code == 200
    assert not q.reads_scene_data(), q.job_reads


@pytest.mark.asyncio
async def test_an_access_row_still_refuses_someone_elses_job(user_client, db, admin_user):
    """Slimming the fetch must not slim the decision."""
    await _seed_job(db, "private-job", clips=1, user_id=admin_user.id)
    _write_clip_file("private-job", "clip_0_instagram.mp4")

    res = await user_client.get("/api/clips/private-job/clip_0_instagram.mp4")
    assert res.status_code == 404

    res = await user_client.get("/api/jobs/private-job/scenes/0/thumbnail")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_an_access_row_carries_the_access_columns_and_nothing_else(db):
    """The row is for the decision alone - reading the job off it raises."""
    from sqlalchemy.exc import MissingGreenlet

    from app.job_repository import get_job_access

    await _seed_job(db, "row-job", clips=1, scenes=5)
    db.expunge_all()

    job = await get_job_access(db, "row-job")

    assert job is not None
    assert job.id == "row-job"
    assert job.user_id == "user-1"
    assert job.project_id is None
    with pytest.raises(MissingGreenlet):
        job.scene_data
    with pytest.raises(MissingGreenlet):
        job.clips


def test_no_handler_reads_more_than_its_partial_row_carries():
    """The guard the runtime cannot give us until the request is already live.

    A handler that fetches an access row and then reads the job's title works
    fine in a synchronous session and raises in ours, so the mistake shows up
    as a 500 in production rather than as a red test. Walk the routes instead:
    inside a handler that calls one of these fetches, ``job`` may be read for
    the columns that fetch loads and passed to the access check, and that is
    all. A scene row is an access row with ``scene_data`` on it, so it gets the
    same treatment with one more column allowed. So does a clip's own job: a
    handler that fetches a clip reads ``job = clip.job``, and that job carries
    the access columns plus the two settings a clip handler asks it for.

    The fetches are found as *calls* rather than as text, because several of
    these handlers are themselves named after one of them
    (``get_clip_transcript`` contains ``get_clip``).
    """
    import ast
    import pathlib

    import app.routes

    access_columns = {"id", "user_id", "project_id"}
    partial_rows = {
        "get_job_access": access_columns,
        "get_job_scenes": access_columns | {"scene_data"},
        # ``clip_repository.get_clip``/``get_clips`` load the clip's job with
        # these columns; see ``_CLIP_JOB_COLUMNS``.
        "get_clip": access_columns | {"platforms", "caption_style"},
        "get_clips": access_columns | {"platforms", "caption_style"},
    }
    offences = []
    for path in sorted(pathlib.Path(app.routes.__path__[0]).glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            called = {
                ast.unparse(inner.func).rsplit(".", 1)[-1]
                for inner in ast.walk(node)
                if isinstance(inner, ast.Call)
            }
            fetches = [f for f in partial_rows if f in called]
            if not fetches:
                continue
            allowed_attrs = set.intersection(*(partial_rows[f] for f in fetches))
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Attribute)
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == "job"
                    and inner.attr not in allowed_attrs
                ):
                    offences.append(f"{path.name}:{node.name} reads job.{inner.attr}")
                if isinstance(inner, ast.Call):
                    args = list(inner.args) + [k.value for k in inner.keywords]
                    if any(isinstance(a, ast.Name) and a.id == "job" for a in args):
                        callee = ast.unparse(inner.func)
                        if callee != "can_access_job":
                            offences.append(f"{path.name}:{node.name} passes job to {callee}")

    assert not offences, offences


@pytest.mark.asyncio
async def test_the_job_detail_still_carries_everything(user_client, db):
    """The slimming is the access check's alone."""
    await _seed_job(db, "whole-job", clips=2, scenes=3)

    res = await user_client.get("/api/jobs/whole-job")
    assert res.status_code == 200
    job = res.json()

    assert len(job["clips"]) == 2
    assert len(job["clips"][0]["exports"]) == 3
    assert job["scene_count"] == 3
