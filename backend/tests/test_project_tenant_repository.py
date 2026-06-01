"""Unit tests for the project and tenant repositories.

Exercised directly against the in-memory DB: project listing-with-stats and
visibility (composing the tenant-scope seam), and tenant/membership CRUD.
"""

import pytest
import pytest_asyncio

from app import project_repository, tenant_repository
from app.db_models import JobRecord, Project, Tenant, TenantMembership, User


@pytest_asyncio.fixture
async def seeded(db):
    alice = User(id="alice", email="a@t.com", name="A", google_id="g-a", role="approved")
    bob = User(id="bob", email="b@t.com", name="B", google_id="g-b", role="approved")
    db.add_all([alice, bob, Tenant(id="t1", name="Team")])
    db.add_all([
        TenantMembership(id="m1", tenant_id="t1", user_id="alice", role="owner"),
        Project(id="p_personal", user_id="alice", name="Personal", tenant_id=None),
        Project(id="p_team", user_id="alice", name="Team Proj", tenant_id="t1"),
        Project(id="p_bob", user_id="bob", name="Bob Proj", tenant_id=None),
    ])
    db.add_all([
        JobRecord(id="j1", user_id="alice", project_id="p_personal", source_type="upload"),
        JobRecord(id="j2", user_id="alice", project_id="p_personal", source_type="upload"),
    ])
    await db.commit()
    return db


# --- project repository ------------------------------------------------------

@pytest.mark.asyncio
async def test_list_visible_with_stats_personal(seeded):
    rows = await project_repository.list_visible_with_stats(
        seeded, user_id="alice", is_admin=False, scope=None, tenant_id=None
    )
    by_id = {p.id: (count, last) for p, count, last in rows}
    assert set(by_id) == {"p_personal"}
    assert by_id["p_personal"][0] == 2  # two jobs


@pytest.mark.asyncio
async def test_list_visible_with_stats_scope_all(seeded):
    rows = await project_repository.list_visible_with_stats(
        seeded, user_id="alice", is_admin=False, scope="all", tenant_id=None
    )
    assert {p.id for p, _, _ in rows} == {"p_personal", "p_team"}


@pytest.mark.asyncio
async def test_create_and_job_count(seeded):
    project = await project_repository.create_project(
        seeded, user_id="bob", name="New", description="d", tenant_id=None
    )
    await seeded.commit()
    assert project.id is not None
    assert await project_repository.job_count(seeded, project.id) == 0
    assert await project_repository.job_count(seeded, "p_personal") == 2


@pytest.mark.asyncio
async def test_delete_project(seeded):
    project = await seeded.get(Project, "p_bob")
    await project_repository.delete_project(seeded, project)
    await seeded.commit()
    assert await seeded.get(Project, "p_bob") is None


# --- tenant repository -------------------------------------------------------

@pytest.mark.asyncio
async def test_create_tenant_with_owner(seeded):
    tenant = await tenant_repository.create_tenant_with_owner(
        seeded, name="Newco", owner_user_id="bob"
    )
    await seeded.commit()
    role = await tenant_repository.get_membership(seeded, tenant.id, "bob")
    assert role.role == "owner"


@pytest.mark.asyncio
async def test_list_member_tenants_with_roles(seeded):
    rows = await tenant_repository.list_member_tenants_with_roles(seeded, "alice")
    assert [(t.id, role) for t, role in rows] == [("t1", "owner")]
    assert await tenant_repository.list_member_tenants_with_roles(seeded, "bob") == []


@pytest.mark.asyncio
async def test_get_tenant_with_members(seeded):
    tenant = await tenant_repository.get_tenant_with_members(seeded, "t1")
    assert tenant is not None
    assert {m.user_id for m in tenant.memberships} == {"alice"}
    assert tenant.memberships[0].user.email == "a@t.com"


@pytest.mark.asyncio
async def test_membership_add_get_delete(seeded):
    m = await tenant_repository.add_membership(
        seeded, tenant_id="t1", user_id="bob", role="member"
    )
    await seeded.commit()
    fetched = await tenant_repository.get_membership(seeded, "t1", "bob")
    assert fetched is not None and fetched.role == "member"
    await tenant_repository.delete_membership(seeded, m)
    await seeded.commit()
    assert await tenant_repository.get_membership(seeded, "t1", "bob") is None


@pytest.mark.asyncio
async def test_find_user_by_email(seeded):
    user = await tenant_repository.find_user_by_email(seeded, "b@t.com")
    assert user is not None and user.id == "bob"
    assert await tenant_repository.find_user_by_email(seeded, "nope@t.com") is None
