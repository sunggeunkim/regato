"""What deleting a project is allowed to cost.

A project is the lightest row in this schema - a name and a description - and
removing one was the most expensive delete in the app, because of what hangs off
it rather than what it holds.

Three collections carry ``delete-orphan``: the project's prompt versions, its
audio tracks and its overlays. Handing the project object to the session meant
each of those was fetched and then deleted a row at a time. A fourth,
``Project.jobs``, carries no cascade at all, so the session's answer was to
*release* the jobs - fetch every one of them whole, ``scene_data`` included, and
issue one ``UPDATE`` per row to null ``project_id``. Deleting the prompt versions
then did the same thing again from the other side: one fetch of every job naming
each version, to null ``prompt_version_id``.

So a project of twenty detected jobs read about 3.6 MB of scene data out of the
database to write two nulls, and the statement count grew with the size of the
project rather than staying put.

These tests count statements and look at what they select, because the shape is
the reason for the cost. They also pin the outcome: a delete that is cheap and
leaves the wrong rows behind - or takes the jobs with it - is not cheaper, it is
broken.
"""

import json

import pytest
from sqlalchemy import event, select

from app import project_repository
from app.db_models import (
    AudioTrack,
    JobRecord,
    Overlay,
    Project,
    PromptVersion,
    Watermark,
)

SCENES = json.dumps(
    [
        {"index": i, "start_time": i, "end_time": i + 1, "description": "x" * 200}
        for i in range(50)
    ]
)


async def _seed_project(
    db,
    project_id: str,
    *,
    jobs: int = 0,
    prompt_versions: int = 0,
    audio_tracks: int = 0,
    overlays: int = 0,
    watermark: bool = False,
    user_id: str = "user-1",
    scenes: bool = True,
) -> None:
    db.add(Project(id=project_id, user_id=user_id, name="A project", description=""))
    await db.flush()
    for index in range(prompt_versions):
        db.add(
            PromptVersion(
                id=f"{project_id}-pv-{index}",
                project_id=project_id,
                user_id=user_id,
                version=index + 1,
                system_prompt="sp",
                user_prompt="up",
            )
        )
    await db.flush()
    for index in range(jobs):
        db.add(
            JobRecord(
                id=f"{project_id}-job-{index}",
                user_id=user_id,
                project_id=project_id,
                prompt_version_id=(
                    f"{project_id}-pv-{index % prompt_versions}"
                    if prompt_versions
                    else None
                ),
                source_type="youtube",
                source_url="https://www.youtube.com/watch?v=abcdefghijk",
                status="complete",
                title=f"Job {index}",
                scene_data=SCENES if scenes else None,
            )
        )
    for index in range(audio_tracks):
        db.add(
            AudioTrack(
                id=f"{project_id}-at-{index}",
                project_id=project_id,
                user_id=user_id,
                filename=f"track{index}.mp3",
                original_name=f"track{index}.mp3",
            )
        )
    for index in range(overlays):
        db.add(
            Overlay(
                id=f"{project_id}-ov-{index}",
                project_id=project_id,
                user_id=user_id,
                overlay_type="intro",
                media_type="video",
                filename=f"intro{index}.mp4",
                original_name=f"intro{index}.mp4",
            )
        )
    if watermark:
        db.add(
            Watermark(
                id=f"{project_id}-wm",
                project_id=project_id,
                user_id=user_id,
                filename="logo.png",
                original_name="logo.png",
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

    @property
    def selects(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().upper().startswith("SELECT")]

    def touching(self, table: str) -> list[str]:
        return [s for s in self.statements if table in s]


# ---------- what it costs ----------


@pytest.mark.asyncio
async def test_deleting_a_project_costs_the_same_however_much_it_holds(db):
    """The statement count is a property of the schema, not of the project."""
    await _seed_project(db, "cost-small", jobs=1, prompt_versions=1, audio_tracks=1, overlays=1)
    await _seed_project(db, "cost-big", jobs=12, prompt_versions=6, audio_tracks=5, overlays=4)

    with _Queries() as small:
        await project_repository.delete_project(db, "cost-small")
        await db.commit()
    with _Queries() as big:
        await project_repository.delete_project(db, "cost-big")
        await db.commit()

    assert len(small.statements) == 6, small.statements
    assert len(small.statements) == len(big.statements), big.statements


@pytest.mark.asyncio
async def test_deleting_a_project_reads_nothing(db):
    """Not one row is fetched on the way to being removed or released."""
    await _seed_project(db, "reads", jobs=5, prompt_versions=3, audio_tracks=2, overlays=2)

    with _Queries() as q:
        await project_repository.delete_project(db, "reads")
        await db.commit()

    # The prompt-version subquery is inside an UPDATE, so nothing is selected
    # back into this process at all.
    assert q.selects == [], q.statements


@pytest.mark.asyncio
async def test_deleting_a_project_never_names_a_jobs_scene_data(db):
    """The heaviest column in the schema stays in the database."""
    await _seed_project(db, "scenes", jobs=4, prompt_versions=2)

    with _Queries() as q:
        await project_repository.delete_project(db, "scenes")
        await db.commit()

    assert not q.touching("scene_data"), q.statements


# ---------- what it does ----------


@pytest.mark.asyncio
async def test_deleting_a_project_releases_its_jobs_rather_than_removing_them(db):
    await _seed_project(db, "release", jobs=3, prompt_versions=2)

    await project_repository.delete_project(db, "release")
    await db.commit()

    rows = (
        await db.execute(
            select(JobRecord.id, JobRecord.project_id, JobRecord.prompt_version_id).where(
                JobRecord.id.like("release-job-%")
            )
        )
    ).all()
    assert len(rows) == 3
    assert all(project_id is None for _, project_id, _ in rows), rows
    assert all(version_id is None for _, _, version_id in rows), rows


@pytest.mark.asyncio
async def test_deleting_a_project_removes_what_is_filed_under_it(db):
    await _seed_project(db, "gone", prompt_versions=2, audio_tracks=2, overlays=1)
    await _seed_project(db, "spared", prompt_versions=1, audio_tracks=1, overlays=1)

    await project_repository.delete_project(db, "gone")
    await db.commit()

    async def survivors(model):
        result = await db.execute(select(model.id).where(model.project_id == "gone"))
        return result.scalars().all()

    assert await survivors(PromptVersion) == []
    assert await survivors(AudioTrack) == []
    assert await survivors(Overlay) == []
    assert await db.get(Project, "gone") is None

    assert await db.get(Project, "spared") is not None
    for model, count in ((PromptVersion, 1), (AudioTrack, 1), (Overlay, 1)):
        result = await db.execute(select(model.id).where(model.project_id == "spared"))
        assert len(result.scalars().all()) == count, model


@pytest.mark.asyncio
async def test_a_job_of_another_project_keeps_its_project(db):
    """The releases are scoped to the project being deleted."""
    await _seed_project(db, "mine", jobs=2, prompt_versions=1)
    await _seed_project(db, "yours", jobs=2, prompt_versions=1)

    await project_repository.delete_project(db, "mine")
    await db.commit()

    rows = (
        await db.execute(
            select(JobRecord.project_id, JobRecord.prompt_version_id).where(
                JobRecord.id.like("yours-job-%")
            )
        )
    ).all()
    assert rows == [("yours", "yours-pv-0"), ("yours", "yours-pv-0")], rows


# ---------- through the endpoint ----------


@pytest.mark.asyncio
async def test_the_endpoint_deletes_and_leaves_no_stale_project_behind(db, user_client):
    """The access check loads the project; the delete must not leave it in the
    session claiming to exist."""
    await _seed_project(db, "endpoint", jobs=2, prompt_versions=1, watermark=True)

    response = await user_client.delete("/api/projects/endpoint")
    assert response.status_code == 200, response.text

    db.expire_all()
    assert await db.get(Project, "endpoint") is None
    jobs = await db.execute(select(JobRecord.project_id).where(JobRecord.id.like("endpoint-job-%")))
    assert jobs.scalars().all() == [None, None]


@pytest.mark.asyncio
async def test_the_endpoint_refuses_somebody_elses_project(db, user_client):
    await _seed_project(db, "theirs", jobs=1, user_id="someone-else")

    response = await user_client.delete("/api/projects/theirs")
    assert response.status_code == 404, response.text
    assert await db.get(Project, "theirs") is not None
