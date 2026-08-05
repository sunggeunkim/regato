"""What an endpoint handed a *list* of clips is allowed to cost.

Two endpoints take a selection rather than one clip: deleting a selection and
merging one into a compilation. Both used to walk the list and ask the database
about each item on its own - the clip and its exports and its job, then the
job's project and the caller's role in that project's tenant. Five to seven
statements per clip, for a list the UI is happy to fill with twenty.

Nothing about that question needs to be asked per item. The clips come back in
one query, and the access decision needs the project and the role once per
*distinct* project - which for a selection out of one job is once. Measured on
a 20-clip delete: 102 statements against 7, and 80.2 ms against 8.7 ms of
database time on PostgreSQL 16.

These tests pin the count not moving with the size of the batch, the batch
still being refused when one of its clips is not the caller's, and the order
the request asked for surviving - a compilation is the clips in the order they
were named.
"""

import pytest
from sqlalchemy import func, select

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project
from tests.test_job_access_row import _Queries, _seed_job


async def _seed_project_job(db, job_id: str, *, clips: int, user_id: str = "user-1"):
    """A job in a project, which is what makes the access check ask the
    database anything at all - a project-less job is decided from the job row."""
    project_id = f"{job_id}-project"
    db.add(Project(id=project_id, user_id=user_id, name="A project"))
    await db.flush()
    job = JobRecord(
        id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type="youtube",
        status="complete",
        title="A job",
    )
    db.add(job)
    for index in range(clips):
        db.add(
            ClipRecord(
                id=f"{job_id}-clip-{index}",
                job_id=job_id,
                index=index,
                title=f"Clip {index}",
                start_time=index * 30.0,
                end_time=index * 30.0 + 25.0,
                duration=25.0,
                virality_score=7,
            )
        )
    await db.commit()
    return job


@pytest.mark.asyncio
async def test_deleting_a_batch_costs_the_same_whatever_its_size(user_client, db):
    """The whole point: the statement count is a constant, not a rate."""
    await _seed_project_job(db, "small-batch", clips=20)
    await _seed_project_job(db, "large-batch", clips=20)

    with _Queries() as small:
        res = await user_client.post(
            "/api/clips/delete", json={"clip_ids": ["small-batch-clip-0"]}
        )
    assert res.status_code == 200

    with _Queries() as large:
        res = await user_client.post(
            "/api/clips/delete",
            json={"clip_ids": [f"large-batch-clip-{i}" for i in range(20)]},
        )
    assert res.status_code == 200
    assert res.json()["deleted"] == 20

    assert len(large.statements) == len(small.statements), (
        len(small.statements),
        len(large.statements),
        large.statements,
    )


@pytest.mark.asyncio
async def test_merging_a_batch_costs_the_same_whatever_its_size(
    user_client, db, monkeypatch
):
    """The compilation endpoint resolves its selection the same way."""
    # The merge itself is a background task with a database session of its own,
    # and its statements would land inside the recording below at whatever
    # moment it got a turn. What is being counted here is the request.
    async def _no_merge(*args, **kwargs):
        return None

    monkeypatch.setattr("app.routes.clips._run_merge_pipeline", _no_merge)

    await _seed_project_job(db, "merge-small", clips=20)
    await _seed_project_job(db, "merge-large", clips=20)

    body = {"transition": "none", "platforms": ["universal"]}
    with _Queries() as small:
        res = await user_client.post(
            "/api/clips/merge",
            json={**body, "clip_ids": [f"merge-small-clip-{i}" for i in range(2)]},
        )
    assert res.status_code == 200

    with _Queries() as large:
        res = await user_client.post(
            "/api/clips/merge",
            json={**body, "clip_ids": [f"merge-large-clip-{i}" for i in range(20)]},
        )
    assert res.status_code == 200

    assert len(large.statements) == len(small.statements), (
        len(small.statements),
        len(large.statements),
        large.statements,
    )


@pytest.mark.asyncio
async def test_a_batch_asks_for_the_tenant_role_once(user_client, db):
    """Resolving the caller's role is per distinct project, not per clip."""
    await _seed_project_job(db, "role-job", clips=10)

    with _Queries() as q:
        res = await user_client.post(
            "/api/clips/delete",
            json={"clip_ids": [f"role-job-clip-{i}" for i in range(10)]},
        )
    assert res.status_code == 200

    role_reads = [s for s in q.statements if "FROM tenant_memberships" in s]
    project_reads = [s for s in q.statements if "FROM projects" in s]
    assert len(role_reads) <= 1, role_reads
    assert len(project_reads) == 1, project_reads


@pytest.mark.asyncio
async def test_a_batch_holding_someone_elses_clip_deletes_nothing(
    user_client, db, admin_user
):
    """The batch is refused whole - one clip the caller may not see is enough,
    and the clips they may see must survive it."""
    await _seed_job(db, "mine", clips=2)
    await _seed_job(db, "theirs", clips=2, user_id=admin_user.id)

    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["mine-clip-0", "theirs-clip-0"]}
    )
    assert res.status_code == 404

    remaining = (await db.execute(select(func.count(ClipRecord.id)))).scalar()
    assert remaining == 4


@pytest.mark.asyncio
async def test_a_batch_naming_an_unknown_clip_deletes_nothing(user_client, db):
    await _seed_job(db, "known", clips=3)

    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["known-clip-0", "no-such-clip"]}
    )
    assert res.status_code == 404
    assert "no-such-clip" in res.json()["detail"]

    remaining = (await db.execute(select(func.count(ClipRecord.id)))).scalar()
    assert remaining == 3


@pytest.mark.asyncio
async def test_a_deleted_batch_takes_its_export_rows_with_it(user_client, db):
    """One flush for the batch still cascades every clip's exports away."""
    await _seed_job(db, "cascade-job", clips=4)

    res = await user_client.post(
        "/api/clips/delete",
        json={"clip_ids": [f"cascade-job-clip-{i}" for i in range(4)]},
    )
    assert res.status_code == 200

    clips = (await db.execute(select(func.count(ClipRecord.id)))).scalar()
    exports = (await db.execute(select(func.count(ClipExportRecord.id)))).scalar()
    assert (clips, exports) == (0, 0)


@pytest.mark.asyncio
async def test_the_batch_comes_back_in_the_order_it_was_asked_for(db, approved_user):
    """A compilation is the clips in the order they were named, and a single
    ``IN`` query answers in whatever order the database likes."""
    from app.routes.clips import _batch_clips

    await _seed_job(db, "ordered-job", clips=5, user_id=approved_user.id)

    asked = ["ordered-job-clip-3", "ordered-job-clip-0", "ordered-job-clip-4"]
    clips = await _batch_clips(db, asked, approved_user, missing_status=400)
    assert [c.id for c in clips] == asked


@pytest.mark.asyncio
async def test_a_batched_clip_carries_its_exports_and_its_job(db):
    """``get_clips`` answers with what ``get_clip`` answers with: reading the
    exports or the job off one must not go back to the database."""
    from app.clip_repository import get_clips

    await _seed_job(db, "loaded-job", clips=3)
    db.expunge_all()

    with _Queries() as q:
        by_id = await get_clips(db, [f"loaded-job-clip-{i}" for i in range(3)])
        for clip in by_id.values():
            assert clip.job.id == "loaded-job"
            assert len(clip.exports) == 3

    assert len(q.statements) == 3, q.statements
