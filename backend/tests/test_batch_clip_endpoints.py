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

from app.db_models import (
    ClipExportRecord,
    ClipRecord,
    JobRecord,
    Project,
    Tenant,
    TenantMembership,
    User,
)
from tests.test_job_access_row import _Queries, _seed_job


async def _seed_project_job(
    db,
    job_id: str,
    *,
    clips: int,
    user_id: str = "user-1",
    tenant_id: str | None = None,
):
    """A job in a project, optionally inside a workspace the caller belongs to.

    A job the caller owns is decided from the job row alone, so a batch of those
    asks the database for neither the project nor the role. Passing a
    ``tenant_id`` with a ``user_id`` other than the caller's is what makes the
    decision need both, which is the case worth counting.
    """
    project_id = f"{job_id}-project"
    if tenant_id:
        db.add(Tenant(id=tenant_id, name="A workspace"))
        db.add(
            TenantMembership(
                id=f"{tenant_id}-member", tenant_id=tenant_id, user_id="user-1", role="member"
            )
        )
        if user_id != "user-1":
            db.add(
                User(
                    id=user_id,
                    email=f"{user_id}@test.com",
                    name=user_id,
                    google_id=f"google-{user_id}",
                    role="approved",
                )
            )
        await db.flush()
    db.add(Project(id=project_id, user_id=user_id, name="A project", tenant_id=tenant_id))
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
    """Resolving the caller's role is per distinct project, not per clip.

    A colleague's clips in a shared workspace, because that is the only shape
    where the role is asked for at all - a batch of the caller's own clips is
    decided from the job rows and asks for neither.
    """
    await _seed_project_job(
        db, "role-job", clips=10, user_id="colleague-1", tenant_id="ten-role"
    )

    with _Queries() as q:
        res = await user_client.post(
            "/api/clips/delete",
            json={"clip_ids": [f"role-job-clip-{i}" for i in range(10)]},
        )
    assert res.status_code == 200

    role_reads = [s for s in q.statements if "FROM tenant_memberships" in s]
    project_reads = [s for s in q.statements if "FROM projects" in s]
    assert len(role_reads) == 1, role_reads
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


class _SweepRecorder:
    """A store that remembers which sweeps it was asked for, and what each one
    was allowed to remove."""

    def __init__(self):
        self.sweeps: list[tuple[str, tuple[str, ...]]] = []
        self.store: dict[str, bytes] = {}

    def upload(self, local_path, key):
        self.store[key] = b""

    def download(self, key, local_path):
        return None

    def delete(self, key):
        self.store.pop(key, None)

    def delete_prefix(self, prefix):
        self.delete_prefixes(prefix, [prefix])

    def delete_prefixes(self, root, prefixes):
        wanted = tuple(prefixes)
        self.sweeps.append((root, wanted))
        doomed = [k for k in self.store if k.startswith(root) and k.startswith(wanted)]
        for key in doomed:
            del self.store[key]

    def stream(self, key, range_header=None, if_none_match=None):
        return None


@pytest.fixture
def sweep_recorder():
    from app.services import storage

    recorder = _SweepRecorder()
    storage._backend_instance = recorder
    return recorder


@pytest.mark.asyncio
async def test_a_batch_delete_sweeps_the_store_once_per_job(
    user_client, db, sweep_recorder
):
    """A prefix sweep costs a listing, and the listing is charged per sweep
    rather than per object. Every clip of a job is filed under the job's own
    clips prefix, so a selection out of one job is one listing however many
    clips it names - and a selection spanning two jobs is two, because a root
    both jobs share would list the whole bucket."""
    from app.services import storage_keys

    await _seed_project_job(db, "sweep-a", clips=20)
    await _seed_project_job(db, "sweep-b", clips=1)

    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["sweep-a-clip-0"]}
    )
    assert res.status_code == 200, res.text
    assert len(sweep_recorder.sweeps) == 1

    sweep_recorder.sweeps.clear()
    res = await user_client.post(
        "/api/clips/delete",
        json={"clip_ids": [f"sweep-a-clip-{i}" for i in range(1, 20)]},
    )
    assert res.status_code == 200, res.text
    assert len(sweep_recorder.sweeps) == 1, sweep_recorder.sweeps
    root, prefixes = sweep_recorder.sweeps[0]
    assert root == storage_keys.job_clips_prefix("sweep-a")
    assert len(prefixes) == 19
    assert all(p.startswith(root) for p in prefixes)

    await _seed_project_job(db, "sweep-c", clips=1)
    sweep_recorder.sweeps.clear()
    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["sweep-b-clip-0", "sweep-c-clip-0"]}
    )
    assert res.status_code == 200, res.text
    assert sorted(root for root, _ in sweep_recorder.sweeps) == [
        storage_keys.job_clips_prefix("sweep-b"),
        storage_keys.job_clips_prefix("sweep-c"),
    ]


@pytest.mark.asyncio
async def test_one_sweep_removes_only_the_clips_the_batch_named(
    user_client, db, sweep_recorder
):
    """Widening the listing to the whole job must not widen what it deletes:
    the clips left behind keep every object they had."""
    from app.services import storage_keys

    await _seed_project_job(db, "keep-job", clips=3)
    for index in range(3):
        name = f"clip_{index + 1:03d}"
        for key in (
            storage_keys.clip_cropped("keep-job", name),
            storage_keys.clip_preview("keep-job", name),
            storage_keys.clip_export("keep-job", f"{name}_youtube.mp4"),
        ):
            sweep_recorder.store[key] = b""
    sweep_recorder.store[storage_keys.job_source("keep-job")] = b""

    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["keep-job-clip-0", "keep-job-clip-2"]}
    )
    assert res.status_code == 200, res.text

    survivors = sorted(sweep_recorder.store)
    assert survivors == sorted(
        [
            storage_keys.clip_cropped("keep-job", "clip_002"),
            storage_keys.clip_preview("keep-job", "clip_002"),
            storage_keys.clip_export("keep-job", "clip_002_youtube.mp4"),
            storage_keys.job_source("keep-job"),
        ]
    )


@pytest.mark.asyncio
async def test_a_batch_delete_removes_only_the_named_clips_local_files(
    user_client, db, sweep_recorder
):
    """The local half of the same sweep: one scan of the job's clips directory
    for the whole batch, and a clip nobody named keeps its files."""
    from app.config import settings

    await _seed_project_job(db, "local-sweep", clips=3)
    clips_dir = settings.data_dir / "jobs" / "local-sweep" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        name = f"clip_{index + 1:03d}"
        for suffix in ("_cropped.mp4", "_captioned.mp4", "_preview.mp4"):
            (clips_dir / f"{name}{suffix}").write_bytes(b"video")
    (clips_dir / "merged.mp4").write_bytes(b"video")

    res = await user_client.post(
        "/api/clips/delete",
        json={"clip_ids": ["local-sweep-clip-0", "local-sweep-clip-1"]},
    )
    assert res.status_code == 200, res.text

    left = sorted(p.name for p in clips_dir.iterdir())
    assert left == [
        "clip_003_captioned.mp4",
        "clip_003_cropped.mp4",
        "clip_003_preview.mp4",
        "merged.mp4",
    ]
