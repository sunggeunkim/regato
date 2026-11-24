"""Unit tests for the clip repository — clip-aggregate persistence in one place.

Exercised directly against the in-memory DB: CRUD, export upsert, deletion
cascade, and the tenant-scoped library search.
"""

import pytest
import pytest_asyncio

from app import clip_repository
from app.auth import can_access_job
from app.db_models import ClipExportRecord, JobRecord, Project, Tenant, TenantMembership, User


@pytest_asyncio.fixture
async def job(db):
    db.add(JobRecord(id="job-1", user_id="u1", source_type="upload", status="complete"))
    await db.commit()
    return "job-1"


async def _add_clip(db, job_id, index=0, title="Clip", exports=None):
    return await clip_repository.add_clip(
        db,
        job_id,
        {
            "index": index,
            "title": title,
            "description": "",
            "start_time": 0.0,
            "end_time": 5.0,
            "duration": 5.0,
            "virality_score": 0,
            "reasoning": "",
            "preview_url": "",
            "exports": exports or [],
        },
    )


@pytest.mark.asyncio
async def test_add_and_get_clip_with_exports(db, job):
    clip = await _add_clip(
        db, job, exports=[{"platform": "instagram", "filename": "a.mp4",
                           "file_size_bytes": 10, "download_url": "/a"}]
    )
    await db.commit()
    fetched = await clip_repository.get_clip(db, clip.id)
    assert fetched is not None
    assert fetched.title == "Clip"
    assert {e.platform for e in fetched.exports} == {"instagram"}


@pytest.mark.asyncio
async def test_update_clip(db, job):
    clip = await _add_clip(db, job)
    await db.commit()
    await clip_repository.update_clip(db, clip.id, title="Renamed", duration=9.0)
    await db.commit()
    fetched = await clip_repository.get_clip(db, clip.id)
    assert fetched.title == "Renamed"
    assert fetched.duration == 9.0


@pytest.mark.asyncio
async def test_clear_clips(db, job):
    await _add_clip(db, job, index=0)
    await _add_clip(db, job, index=1)
    await db.commit()
    await clip_repository.clear_clips(db, job)
    await db.commit()
    from sqlalchemy import func, select
    remaining = (await db.execute(
        select(func.count()).select_from(JobRecord).where(JobRecord.id == job)
    )).scalar()
    assert remaining == 1  # job survives; its clips are gone
    from app.db_models import ClipRecord
    clip_count = (await db.execute(select(func.count(ClipRecord.id)))).scalar()
    assert clip_count == 0


@pytest.mark.asyncio
async def test_delete_clip_cascades_exports(db, job):
    clip = await _add_clip(
        db, job, exports=[{"platform": "youtube", "filename": "y.mp4",
                          "file_size_bytes": 1, "download_url": "/y"}]
    )
    await db.commit()
    target = await clip_repository.get_clip(db, clip.id)
    await clip_repository.delete_clip(db, target)
    await db.commit()
    from sqlalchemy import func, select
    exports = (await db.execute(select(func.count(ClipExportRecord.id)))).scalar()
    assert exports == 0


@pytest.mark.asyncio
async def test_upsert_clip_export_inserts_then_updates(db, job):
    clip = await _add_clip(db, job)
    await db.commit()
    loaded = await clip_repository.get_clip(db, clip.id)

    # Insert
    await clip_repository.upsert_clip_export(
        db, loaded, platform="tiktok", filename="t1.mp4", file_size_bytes=100, download_url="/t1"
    )
    await db.commit()
    refetched = await clip_repository.get_clip(db, clip.id)
    assert len(refetched.exports) == 1
    assert refetched.exports[0].filename == "t1.mp4"

    # Update in place (same platform → no new row)
    await clip_repository.upsert_clip_export(
        db, refetched, platform="tiktok", filename="t2.mp4", file_size_bytes=200, download_url="/t2"
    )
    await db.commit()
    final = await clip_repository.get_clip(db, clip.id)
    assert len(final.exports) == 1
    assert final.exports[0].filename == "t2.mp4"
    assert final.exports[0].file_size_bytes == 200


# --- scoped library search ---------------------------------------------------

@pytest_asyncio.fixture
async def library_world(db):
    alice = User(id="alice", email="a@t.com", name="A", google_id="g-a", role="approved",
                 active_tenant_id="t1")
    bob = User(id="bob", email="b@t.com", name="B", google_id="g-b", role="approved",
               active_tenant_id="t1")
    db.add_all([alice, bob, Tenant(id="t1", name="Team")])
    db.add_all([
        TenantMembership(id="m1", tenant_id="t1", user_id="alice", role="owner"),
        TenantMembership(id="m2", tenant_id="t1", user_id="bob", role="member"),
        Project(id="p1", user_id="alice", name="P", tenant_id="t1"),
    ])
    db.add_all([
        JobRecord(id="ja", user_id="alice", project_id="p1", source_type="upload",
                  status="complete", shared_with_tenant=False),
        JobRecord(id="jb", user_id="bob", project_id="p1", source_type="upload",
                  status="complete"),
        JobRecord(id="ja_pending", user_id="alice", project_id="p1", source_type="upload",
                  status="processing"),
    ])
    await db.commit()
    await _add_clip(db, "ja", title="Alice clip")
    await _add_clip(db, "jb", title="Bob clip")
    await _add_clip(db, "ja_pending", title="Not complete")
    await db.commit()
    return db


@pytest.mark.asyncio
async def test_search_clips_owner_sees_own_completed_only(library_world):
    clips, total = await clip_repository.search_clips(
        library_world, user_id="alice", active_tenant_id=None
    )
    titles = {c.title for c in clips}
    assert titles == {"Alice clip"}  # not the processing one, not bob's
    assert total == 1


@pytest.mark.asyncio
async def test_search_clips_includes_shared_tenant(library_world):
    job = await library_world.get(JobRecord, "ja")
    job.shared_with_tenant = True
    await library_world.commit()
    clips, _ = await clip_repository.search_clips(
        library_world, user_id="bob", active_tenant_id="t1"
    )
    assert {c.title for c in clips} == {"Bob clip", "Alice clip"}


@pytest.mark.asyncio
async def test_every_library_clip_opens_on_its_job_page(library_world):
    """A library card's "Open in job" and copied link go to the clip's job page,
    which checks access with a different rule from the one the library lists
    by. A clip listed under that link has to be one the viewer can open."""
    job = await library_world.get(JobRecord, "ja")
    job.shared_with_tenant = True
    await library_world.commit()
    bob = await library_world.get(User, "bob")

    clips, _ = await clip_repository.search_clips(
        library_world, user_id="bob", active_tenant_id="t1"
    )

    assert {c.job_id for c in clips} == {"ja", "jb"}
    for clip in clips:
        job = await library_world.get(JobRecord, clip.job_id)
        assert await can_access_job(library_world, job, bob), clip.job_id


@pytest.mark.asyncio
async def test_search_clips_text_filter(library_world):
    clips, total = await clip_repository.search_clips(
        library_world, user_id="alice", active_tenant_id=None, search="Alice"
    )
    assert total == 1
    clips, total = await clip_repository.search_clips(
        library_world, user_id="alice", active_tenant_id=None, search="nomatch"
    )
    assert total == 0
