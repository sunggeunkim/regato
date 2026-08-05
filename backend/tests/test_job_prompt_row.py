"""What a job's own page is allowed to cost the second time round.

Opening a job does not make one request for the job. The page fetches the job,
and then - for every AI, scene and story job, which is all of them bar the
manual ones - it fetches the prompt panel beside it: which prompt produced
these clips, so somebody can edit it and run again. That panel prints five
fields of one row.

It used to ask for the job's whole graph to get them. So a page view read every
clip, every export of every clip, the tags, the project, the creator and the
job's own ``scene_data`` - hundreds of kilobytes on a detected hour of video -
*twice*, once for the page and once for the five fields beside it.

Three more handlers had the same shape for smaller reasons: cancelling a job
reads what it is doing, sharing one reads who owns it and which project it is
in, and renaming one reads nothing at all before it writes. Each fetched the
graph to get there.

These tests count statements and look at what they select, because the shape is
the reason for the cost, and they pin the answers too - a fetch that is cheap
and comes back with the wrong prompt is not cheaper, it is broken.
"""

import json

import pytest
from sqlalchemy import event, select

from app.db_models import (
    ClipExportRecord,
    ClipRecord,
    JobRecord,
    Project,
    PromptVersion,
)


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

    def touching(self, fragment: str) -> list[str]:
        return [s for s in self.statements if fragment in s]


async def _seed(
    db,
    job_id: str,
    *,
    clips: int = 0,
    scenes: int = 0,
    with_prompt: bool = True,
    user_id: str = "user-1",
    status: str = "complete",
) -> None:
    """A job in a project, optionally with a prompt version behind it."""
    project_id = f"{job_id}-project"
    db.add(Project(id=project_id, user_id=user_id, name="A project"))
    prompt_version_id = None
    if with_prompt:
        prompt_version_id = f"{job_id}-pv"
        db.add(
            PromptVersion(
                id=prompt_version_id,
                project_id=project_id,
                user_id=user_id,
                version=3,
                system_prompt="Find the good bits.",
                user_prompt="Keep it funny.",
                min_clip_duration=20,
                max_clip_duration=45,
            )
        )
    db.add(
        JobRecord(
            id=job_id,
            user_id=user_id,
            project_id=project_id,
            prompt_version_id=prompt_version_id,
            source_type="youtube",
            source_url="https://www.youtube.com/watch?v=abcdefghijk",
            status=status,
            mode="ai",
            title="A job",
            scene_data=json.dumps(
                [
                    {"index": i, "start_time": i, "end_time": i + 1, "description": "x" * 200}
                    for i in range(scenes)
                ]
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
        for platform in ("instagram", "youtube", "tiktok", "universal"):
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


# ---------- the prompt panel ----------


@pytest.mark.asyncio
async def test_the_prompt_panel_reads_one_row_and_its_prompt(user_client, db):
    """One statement, and nothing about the clips or the scenes in it."""
    await _seed(db, "prompt-cost", clips=5, scenes=30)

    with _Queries() as q:
        response = await user_client.get("/api/jobs/prompt-cost/prompt-details")

    assert response.status_code == 200
    selects = [s for s in q.statements if s.lstrip().upper().startswith("SELECT")]
    # The session lookup, then the job with its prompt version joined on.
    assert len(selects) == 2, selects
    job_read = selects[-1]
    assert "prompt_versions" in job_read
    assert "jobs.scene_data" not in job_read
    assert not q.touching("clips.title")
    assert not q.touching("clip_exports")


@pytest.mark.asyncio
async def test_the_prompt_panel_still_answers_with_the_jobs_own_prompt(user_client, db):
    await _seed(db, "prompt-answer")

    response = await user_client.get("/api/jobs/prompt-answer/prompt-details")

    assert response.status_code == 200
    assert response.json() == {
        "system_prompt": "Find the good bits.",
        "user_prompt": "Keep it funny.",
        "min_clip_duration": 20,
        "max_clip_duration": 45,
        "version": 3,
    }


@pytest.mark.asyncio
async def test_a_job_with_no_prompt_version_still_gets_the_defaults(user_client, db):
    """The join is an outer one, because most jobs carry no version."""
    from app.services.analyzer import DEFAULT_SYSTEM_PROMPT

    await _seed(db, "prompt-none", with_prompt=False)

    response = await user_client.get("/api/jobs/prompt-none/prompt-details")

    assert response.status_code == 200
    assert response.json() == {
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "user_prompt": None,
        "min_clip_duration": 15,
        "max_clip_duration": 60,
        "version": None,
    }


@pytest.mark.asyncio
async def test_the_prompt_panel_still_refuses_someone_elses_job(user_client, db, admin_user):
    await _seed(db, "prompt-theirs", user_id=admin_user.id)

    response = await user_client.get("/api/jobs/prompt-theirs/prompt-details")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_prompt_row_carries_the_prompt_and_nothing_else(db):
    """Reading anything else off one raises rather than issuing a query."""
    from sqlalchemy.exc import MissingGreenlet

    from app.job_repository import get_job_prompt

    await _seed(db, "prompt-row", clips=2, scenes=3)
    db.expunge_all()

    job = await get_job_prompt(db, "prompt-row")

    assert job.id == "prompt-row"
    assert job.user_id == "user-1"
    assert job.project_id == "prompt-row-project"
    assert job.prompt_version.system_prompt == "Find the good bits."
    for column in ("scene_data", "title", "status"):
        with pytest.raises(MissingGreenlet):
            getattr(job, column)
    with pytest.raises(MissingGreenlet):
        job.clips


# ---------- the three smaller ones ----------


@pytest.mark.asyncio
async def test_cancelling_a_job_does_not_read_its_clips_or_scenes(user_client, db):
    await _seed(db, "cancel-cost", clips=5, scenes=30, status="transcribing")

    with _Queries() as q:
        response = await user_client.post("/api/jobs/cancel-cost/cancel")

    assert response.status_code == 200
    assert not q.touching("jobs.scene_data")
    assert not q.touching("clips.title")
    assert not q.touching("clip_exports")

    await db.rollback()
    status = await db.execute(select(JobRecord.status).where(JobRecord.id == "cancel-cost"))
    assert status.scalar_one() == "cancelled"


@pytest.mark.asyncio
async def test_renaming_a_job_reads_the_graph_once_rather_than_twice(user_client, db):
    """The decision takes an access row; only the answer takes the graph."""
    await _seed(db, "rename-cost", clips=5, scenes=30)

    with _Queries() as q:
        response = await user_client.patch(
            "/api/jobs/rename-cost", json={"title": "A better name"}
        )

    assert response.status_code == 200
    assert response.json()["title"] == "A better name"
    # The clips are read once, for the response - not again to decide.
    assert len(q.touching("clips.title")) == 1
    assert len(q.touching("jobs.scene_data")) == 1


@pytest.mark.asyncio
async def test_sharing_a_job_does_not_read_its_clips_or_scenes(user_client, db):
    await _seed(db, "share-cost", clips=5, scenes=30)
    project = await db.get(Project, "share-cost-project")
    project.tenant_id = "tenant-1"
    await db.commit()

    with _Queries() as q:
        response = await user_client.post("/api/jobs/share-cost/share")

    assert response.status_code == 200
    assert not q.touching("jobs.scene_data")
    assert not q.touching("clips.title")

    await db.rollback()
    shared = await db.execute(
        select(JobRecord.shared_with_tenant).where(JobRecord.id == "share-cost")
    )
    assert shared.scalar_one() is True

    with _Queries() as q:
        response = await user_client.post("/api/jobs/share-cost/unshare")

    assert response.status_code == 200
    assert not q.touching("jobs.scene_data")

    await db.rollback()
    shared = await db.execute(
        select(JobRecord.shared_with_tenant).where(JobRecord.id == "share-cost")
    )
    assert shared.scalar_one() is False


@pytest.mark.asyncio
async def test_sharing_still_refuses_a_job_that_is_not_yours(user_client, db, admin_user):
    await _seed(db, "share-theirs", user_id=admin_user.id)

    response = await user_client.post("/api/jobs/share-theirs/share")

    assert response.status_code == 403
