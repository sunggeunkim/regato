"""Unit tests for the tenant-scope seam.

Two families are exercised:
- Pure access-grant decisions (no DB): given the objects and a pre-fetched
  tenant role, is read/write granted?
- Query visibility predicates: executed against the in-memory DB with seeded
  users/tenants/projects/jobs, asserting exactly which rows are visible.
"""

import pytest
import pytest_asyncio
from sqlalchemy import select

from app import tenant_scope
from app.db_models import JobRecord, Project, Tenant, TenantMembership, User


# --------------------------------------------------------------------------
# Pure access-grant decisions
# --------------------------------------------------------------------------

class _U:
    def __init__(self, id, role="approved"):
        self.id = id
        self.role = role


class _P:
    def __init__(self, user_id, tenant_id=None):
        self.user_id = user_id
        self.tenant_id = tenant_id


class _J:
    def __init__(self, user_id, project_id=None):
        self.user_id = user_id
        self.project_id = project_id


def test_project_read_granted_to_owner():
    project = _P(user_id="alice")
    assert tenant_scope.can_read_project(project, _U("alice"), tenant_role=None)


def test_project_read_granted_to_admin():
    project = _P(user_id="alice", tenant_id="t1")
    assert tenant_scope.can_read_project(project, _U("bob", role="admin"), tenant_role=None)


def test_project_read_granted_to_any_tenant_member():
    project = _P(user_id="alice", tenant_id="t1")
    assert tenant_scope.can_read_project(project, _U("bob"), tenant_role="viewer")


def test_project_read_denied_to_stranger():
    project = _P(user_id="alice", tenant_id="t1")
    assert not tenant_scope.can_read_project(project, _U("bob"), tenant_role=None)


def test_project_read_denied_when_no_tenant_and_not_owner():
    project = _P(user_id="alice", tenant_id=None)
    assert not tenant_scope.can_read_project(project, _U("bob"), tenant_role="owner")


def test_project_write_granted_to_write_roles():
    project = _P(user_id="alice", tenant_id="t1")
    for role in ("owner", "admin", "member"):
        assert tenant_scope.can_write_project(project, _U("bob"), tenant_role=role)


def test_project_write_denied_to_viewer():
    project = _P(user_id="alice", tenant_id="t1")
    assert not tenant_scope.can_write_project(project, _U("bob"), tenant_role="viewer")


def test_job_read_granted_to_owner_and_member():
    job = _J(user_id="alice", project_id="p1")
    assert tenant_scope.can_read_job(job, _U("alice"), tenant_role=None)
    assert tenant_scope.can_read_job(job, _U("bob"), tenant_role="viewer")


def test_job_read_denied_to_stranger():
    job = _J(user_id="alice", project_id="p1")
    assert not tenant_scope.can_read_job(job, _U("bob"), tenant_role=None)


# --------------------------------------------------------------------------
# Query visibility predicates against a seeded DB
# --------------------------------------------------------------------------

@pytest_asyncio.fixture
async def world(db):
    """Two users, one tenant; a spread of projects and jobs.

    alice owns tenant t1; bob is a member. carol is unrelated.
    """
    alice = User(id="alice", email="a@t.com", name="A", google_id="g-a", role="approved",
                 active_tenant_id="t1")
    bob = User(id="bob", email="b@t.com", name="B", google_id="g-b", role="approved",
               active_tenant_id="t1")
    carol = User(id="carol", email="c@t.com", name="C", google_id="g-c", role="approved")
    tenant = Tenant(id="t1", name="Team")
    db.add_all([alice, bob, carol, tenant])
    db.add_all([
        TenantMembership(id="m1", tenant_id="t1", user_id="alice", role="owner"),
        TenantMembership(id="m2", tenant_id="t1", user_id="bob", role="member"),
    ])
    # Projects
    db.add_all([
        Project(id="p_team", user_id="alice", name="Team P", tenant_id="t1"),
        Project(id="p_alice", user_id="alice", name="Alice Personal", tenant_id=None),
        Project(id="p_carol", user_id="carol", name="Carol Personal", tenant_id=None),
    ])
    # Jobs
    db.add_all([
        JobRecord(id="j_team", user_id="alice", project_id="p_team", source_type="upload"),
        JobRecord(id="j_alice_personal", user_id="alice", project_id="p_alice",
                  source_type="upload"),
        JobRecord(id="j_alice_noproject", user_id="alice", project_id=None,
                  source_type="upload"),
        JobRecord(id="j_carol", user_id="carol", project_id="p_carol", source_type="upload"),
    ])
    await db.commit()
    return db


async def _job_ids(db, predicate):
    result = await db.execute(select(JobRecord.id).where(predicate))
    return set(result.scalars().all())


@pytest.mark.asyncio
async def test_visible_jobs_in_tenant_context(world):
    # bob, in tenant t1, sees every job in the tenant's projects (even alice's)
    ids = await _job_ids(world, tenant_scope.visible_jobs("bob", "t1"))
    assert ids == {"j_team"}


@pytest.mark.asyncio
async def test_visible_jobs_in_personal_context(world):
    # alice, personal context: own jobs with no project or in personal projects
    ids = await _job_ids(world, tenant_scope.visible_jobs("alice", None))
    assert ids == {"j_alice_personal", "j_alice_noproject"}


@pytest.mark.asyncio
async def test_visible_jobs_personal_excludes_others(world):
    ids = await _job_ids(world, tenant_scope.visible_jobs("carol", None))
    assert ids == {"j_carol"}


@pytest.mark.asyncio
async def test_library_clips_owner_only_without_tenant(world):
    ids = await _job_ids(world, tenant_scope.library_clips("alice", None))
    assert ids == {"j_team", "j_alice_personal", "j_alice_noproject"}


@pytest.mark.asyncio
async def test_library_clips_includes_shared_tenant_jobs(world):
    # Mark alice's team job as shared; bob should then see it alongside his own
    job = await world.get(JobRecord, "j_team")
    job.shared_with_tenant = True
    await world.commit()
    ids = await _job_ids(world, tenant_scope.library_clips("bob", "t1"))
    assert "j_team" in ids
    # An unshared tenant job stays invisible to bob
    assert "j_alice_personal" not in ids


@pytest.mark.asyncio
async def test_visible_projects_personal(world):
    result = await world.execute(
        select(Project.id).where(
            tenant_scope.visible_projects(
                "alice", is_admin=False, scope=None, tenant_id=None, member_tenant_ids=["t1"]
            )
        )
    )
    assert set(result.scalars().all()) == {"p_alice"}


@pytest.mark.asyncio
async def test_visible_projects_by_tenant_for_member(world):
    result = await world.execute(
        select(Project.id).where(
            tenant_scope.visible_projects(
                "bob", is_admin=False, scope=None, tenant_id="t1", member_tenant_ids=["t1"]
            )
        )
    )
    assert set(result.scalars().all()) == {"p_team"}


@pytest.mark.asyncio
async def test_visible_projects_by_tenant_denied_to_nonmember(world):
    result = await world.execute(
        select(Project.id).where(
            tenant_scope.visible_projects(
                "carol", is_admin=False, scope=None, tenant_id="t1", member_tenant_ids=[]
            )
        )
    )
    assert set(result.scalars().all()) == set()


@pytest.mark.asyncio
async def test_visible_projects_scope_all(world):
    result = await world.execute(
        select(Project.id).where(
            tenant_scope.visible_projects(
                "alice", is_admin=False, scope="all", tenant_id=None, member_tenant_ids=["t1"]
            )
        )
    )
    # personal projects owned by alice + every project in tenants she belongs to
    assert set(result.scalars().all()) == {"p_alice", "p_team"}


# --------------------------------------------------------------------------
# Stored-transcript scopes
# --------------------------------------------------------------------------

def test_a_youtube_video_is_filed_globally():
    """Public content: an entry says nothing the requester could not have
    fetched for themselves, and sharing it is where the reuse lives."""
    assert (
        tenant_scope.transcript_scope("youtube:dQw4w9WgXcQ", user_id="alice", tenant_id="t1")
        == "global"
    )
    assert (
        tenant_scope.transcript_scope("youtube:dQw4w9WgXcQ", user_id="carol", tenant_id=None)
        == "global"
    )


def test_an_upload_is_filed_under_whoever_the_job_belongs_to():
    digest = "sha256:" + "cd" * 32
    assert (
        tenant_scope.transcript_scope(digest, user_id="alice", tenant_id="t1")
        == "tenant:t1"
    )
    # No tenant means the job belongs to the person who made it and nobody else.
    assert (
        tenant_scope.transcript_scope(digest, user_id="alice", tenant_id=None)
        == "user:alice"
    )


def test_a_key_of_neither_kind_is_refused_rather_than_filed_somewhere():
    with pytest.raises(ValueError):
        tenant_scope.transcript_scope("ftp:whatever", user_id="alice", tenant_id=None)


def test_scope_becomes_a_path_by_splitting_on_the_colon():
    assert tenant_scope.scope_path("global") == "global"
    assert tenant_scope.scope_path("tenant:t1") == "tenant/t1"
    assert tenant_scope.scope_path("user:alice") == "user/alice"


def test_a_scope_this_module_did_not_mint_never_becomes_a_path():
    for bad in ("tenant:../..", "tenant:a/b", "team:t1", "tenant:", "tenant"):
        with pytest.raises(ValueError):
            tenant_scope.scope_path(bad)


@pytest_asyncio.fixture
async def transcripts(db):
    """One entry per scope, all for different videos."""
    from app.db_models import TranscriptRecord

    db.add_all([
        TranscriptRecord(
            id="tr_global", source_key="youtube:aaaaaaaaaaa", model_size="m",
            scope="global", storage_key="k1", segment_count=1, duration=1.0,
            language="en",
        ),
        TranscriptRecord(
            id="tr_t1", source_key="sha256:" + "11" * 32, model_size="m",
            scope="tenant:t1", storage_key="k2", segment_count=1, duration=1.0,
            language="en",
        ),
        TranscriptRecord(
            id="tr_t2", source_key="sha256:" + "22" * 32, model_size="m",
            scope="tenant:t2", storage_key="k3", segment_count=1, duration=1.0,
            language="en",
        ),
        TranscriptRecord(
            id="tr_alice", source_key="sha256:" + "33" * 32, model_size="m",
            scope="user:alice", storage_key="k4", segment_count=1, duration=1.0,
            language="en",
        ),
    ])
    await db.commit()
    return db


async def _transcript_ids(db, predicate):
    from app.db_models import TranscriptRecord

    result = await db.execute(select(TranscriptRecord.id).where(predicate))
    return set(result.scalars().all())


@pytest.mark.asyncio
async def test_a_global_entry_is_visible_from_any_tenant(transcripts):
    for user_id, tenant_id in (("alice", "t1"), ("bob", "t2"), ("carol", None)):
        ids = await _transcript_ids(
            transcripts, tenant_scope.visible_transcripts(user_id, tenant_id)
        )
        assert "tr_global" in ids


@pytest.mark.asyncio
async def test_one_tenants_upload_entry_is_invisible_to_another(transcripts):
    ids = await _transcript_ids(
        transcripts, tenant_scope.visible_transcripts("alice", "t1")
    )
    assert ids == {"tr_global", "tr_t1"}


@pytest.mark.asyncio
async def test_a_personal_upload_entry_is_visible_only_to_its_owner(transcripts):
    mine = await _transcript_ids(
        transcripts, tenant_scope.visible_transcripts("alice", None)
    )
    theirs = await _transcript_ids(
        transcripts, tenant_scope.visible_transcripts("bob", None)
    )
    assert mine == {"tr_global", "tr_alice"}
    assert theirs == {"tr_global"}
