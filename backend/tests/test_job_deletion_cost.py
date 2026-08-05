"""What throwing a job's clips away is allowed to cost.

Two things in this app remove a job's clips: deleting the job, and retrying it
(a retry re-renders every clip, so the old ones go first). Both used to hand
the clip *objects* to the session and let it work out the rest, and that is the
expensive way round. A clip's exports have ``delete-orphan`` on them, so the
flush has to know which export rows belong to each clip before it can remove
them - and a clip fetched on its own does not arrive with them. So it is a
``SELECT`` of one clip's exports, a ``DELETE`` of those, and a ``DELETE`` of
the clip, over and over: 61 statements for a 20-clip job, where two say the
same thing.

Deleting the job carried a second helping of the same idea. The handler fetched
the job to decide whether the caller may delete it, and the fetch it used was
the whole graph - the clips, every export of every clip, the tags, the project,
the prompt version, the creator, and the job's own ``scene_data``, which on a
detected hour of video is hundreds of kilobytes. All of it read out of the
database to be dropped a moment later.

These tests count statements and look at what they select, because the shape is
the reason for the cost. They also pin the outcome, because a delete that is
cheap and leaves rows behind is not cheaper, it is broken.
"""

import json

import pytest
from sqlalchemy import event, select, text

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Tag, job_tags


async def _seed_job(
    db,
    job_id: str,
    *,
    clips: int = 0,
    exports_each: int = 4,
    scenes: int = 0,
    user_id: str = "user-1",
    status: str = "complete",
):
    db.add(
        JobRecord(
            id=job_id,
            user_id=user_id,
            source_type="youtube",
            source_url="https://www.youtube.com/watch?v=abcdefghijk",
            status=status,
            title="A job",
            scene_data=json.dumps(
                [{"index": i, "start_time": i, "end_time": i + 1, "description": "x" * 200}
                 for i in range(scenes)]
            )
            if scenes
            else None,
        )
    )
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
        for platform in ("instagram", "youtube", "tiktok", "universal")[:exports_each]:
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

    def touching(self, table: str) -> list[str]:
        return [s for s in self.statements if table in s]


async def _counts(db, job_id: str) -> tuple[int, int, int]:
    """How many job, clip and export rows this job still has.

    The exports are found by the ids ``_seed_job`` gave them rather than
    through their clips, because a clip that has gone cannot lead to the export
    rows it was supposed to take with it - which is the mistake being guarded
    against.
    """
    jobs = await db.execute(select(JobRecord.id).where(JobRecord.id == job_id))
    clips = await db.execute(select(ClipRecord.id).where(ClipRecord.job_id == job_id))
    exports = await db.execute(
        select(ClipExportRecord.id).where(
            ClipExportRecord.id.like(f"{job_id}-clip-%")
        )
    )
    return (
        len(jobs.scalars().all()),
        len(clips.scalars().all()),
        len(exports.scalars().all()),
    )


# ---------- clearing a job's clips ----------


@pytest.mark.asyncio
async def test_clearing_a_jobs_clips_costs_the_same_however_many_there_are(db):
    """Two statements, not three per clip."""
    from app.clip_repository import clear_clips

    await _seed_job(db, "clear-small", clips=2)
    await _seed_job(db, "clear-big", clips=12)

    with _Queries() as small:
        await clear_clips(db, "clear-small")
        await db.commit()
    with _Queries() as big:
        await clear_clips(db, "clear-big")
        await db.commit()

    assert len(small.touching("clips")) == 2, small.statements
    assert len(small.touching("clips")) == len(big.touching("clips")), big.statements


@pytest.mark.asyncio
async def test_clearing_a_jobs_clips_reads_no_clip(db):
    """The rows are not fetched on the way to being removed."""
    from app.clip_repository import clear_clips

    await _seed_job(db, "clear-reads", clips=5)

    with _Queries() as q:
        await clear_clips(db, "clear-reads")
        await db.commit()

    assert not [s for s in q.statements if s.lstrip().upper().startswith("SELECT")], q.statements


@pytest.mark.asyncio
async def test_clearing_a_jobs_clips_removes_them_and_their_exports(db):
    from app.clip_repository import clear_clips

    await _seed_job(db, "clear-gone", clips=3)
    await _seed_job(db, "clear-spared", clips=2)

    await clear_clips(db, "clear-gone")
    await db.commit()

    assert await _counts(db, "clear-gone") == (1, 0, 0)
    assert await _counts(db, "clear-spared") == (1, 2, 8)


# ---------- deleting a job ----------


@pytest.mark.asyncio
async def test_deleting_a_job_does_not_load_its_clips_or_its_scenes(user_client, db):
    await _seed_job(db, "del-cost", clips=6, scenes=200)

    with _Queries() as q:
        res = await user_client.delete("/api/jobs/del-cost")

    assert res.status_code == 200
    assert not [s for s in q.statements if "clips.title" in s], q.statements
    assert not [s for s in q.statements if "jobs.scene_data" in s], q.statements


@pytest.mark.asyncio
async def test_deleting_a_job_costs_the_same_however_many_clips_it_has(user_client, db):
    await _seed_job(db, "del-small", clips=1)
    await _seed_job(db, "del-big", clips=12)

    with _Queries() as small:
        assert (await user_client.delete("/api/jobs/del-small")).status_code == 200
    with _Queries() as big:
        assert (await user_client.delete("/api/jobs/del-big")).status_code == 200

    assert len(small.statements) == len(big.statements), (
        small.statements,
        big.statements,
    )


@pytest.mark.asyncio
async def test_deleting_a_job_removes_its_clips_exports_and_tag_links(user_client, db):
    await _seed_job(db, "del-rows", clips=3)
    await _seed_job(db, "del-neighbour", clips=2)
    db.add(Tag(id="tag-del", user_id="user-1", name="keep", color="#fff"))
    await db.commit()
    await db.execute(
        job_tags.insert().values(job_id="del-rows", tag_id="tag-del")
    )
    await db.execute(
        job_tags.insert().values(job_id="del-neighbour", tag_id="tag-del")
    )
    await db.commit()

    res = await user_client.delete("/api/jobs/del-rows")
    assert res.status_code == 200

    assert await _counts(db, "del-rows") == (0, 0, 0)
    assert await _counts(db, "del-neighbour") == (1, 2, 8)
    links = await db.execute(text("SELECT job_id FROM job_tags"))
    assert [row[0] for row in links.all()] == ["del-neighbour"]
    # The tag itself belongs to the user, not to the job.
    assert (await db.execute(select(Tag.id).where(Tag.id == "tag-del"))).scalar() == "tag-del"


@pytest.mark.asyncio
async def test_a_running_job_is_still_refused(user_client, db):
    await _seed_job(db, "del-running", clips=2, status="transcribing")

    res = await user_client.delete("/api/jobs/del-running")

    assert res.status_code == 400
    assert await _counts(db, "del-running") == (1, 2, 8)


@pytest.mark.asyncio
async def test_somebody_elses_job_is_still_not_deletable(user_client, db, admin_user):
    await _seed_job(db, "del-theirs", clips=2, user_id=admin_user.id)

    res = await user_client.delete("/api/jobs/del-theirs")

    assert res.status_code == 404
    assert await _counts(db, "del-theirs") == (1, 2, 8)


# ---------- retrying a job ----------


@pytest.mark.asyncio
async def test_retrying_a_job_does_not_load_its_clips_or_its_scenes(user_client, db):
    """A retry throws the clips away, so fetching them first buys nothing."""
    from app.config import settings

    await _seed_job(db, "retry-cost", clips=6, scenes=200)
    source = settings.data_dir / "jobs" / "retry-cost" / "source.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"not really a video")

    with _Queries() as q:
        res = await user_client.post("/api/jobs/retry-cost/retry")

    assert res.status_code == 200
    assert not [s for s in q.statements if "clips.title" in s], q.statements
    assert not [s for s in q.statements if "jobs.scene_data" in s], q.statements
    assert await _counts(db, "retry-cost") == (1, 0, 0)
