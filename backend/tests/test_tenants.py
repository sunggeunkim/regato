import secrets
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db_models import (
    JobRecord,
    Project,
    Session as SessionModel,
    User,
)
from app.main import app
from tests.conftest import TestSessionLocal, _create_session_for


# ── Fixtures ─────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def second_user(db):
    user = User(
        id="user-2",
        email="user2@test.com",
        name="Second User",
        google_id="google-user2",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def second_client(second_user, db):
    token = await _create_session_for(db, second_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def third_user(db):
    user = User(
        id="user-3",
        email="user3@test.com",
        name="Third User",
        google_id="google-user3",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest_asyncio.fixture
async def third_client(third_user, db):
    token = await _create_session_for(db, third_user.id)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"session_id": token},
    ) as client:
        yield client


# ── Tenant CRUD ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "My Team"})
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "My Team"
    assert "id" in data

    # Verify the creator is the owner by fetching the tenant
    res = await user_client.get(f"/api/tenants/{data['id']}")
    tenant = res.json()
    assert len(tenant["members"]) == 1
    assert tenant["members"][0]["role"] == "owner"


@pytest.mark.asyncio
async def test_list_tenants_only_mine(user_client, second_client):
    await user_client.post("/api/tenants", json={"name": "Team A"})
    await second_client.post("/api/tenants", json={"name": "Team B"})

    res = await user_client.get("/api/tenants")
    assert res.status_code == 200
    tenants = res.json()["tenants"]
    assert len(tenants) == 1
    assert tenants[0]["name"] == "Team A"


@pytest.mark.asyncio
async def test_get_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    res = await user_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 200
    assert res.json()["name"] == "Team"


@pytest.mark.asyncio
async def test_non_member_cannot_get_tenant(user_client, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Private"})
    tid = res.json()["id"]

    res = await second_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_update_tenant_name(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Old Name"})
    tid = res.json()["id"]

    res = await user_client.patch(f"/api/tenants/{tid}", json={"name": "New Name"})
    assert res.status_code == 200
    assert res.json()["name"] == "New Name"


@pytest.mark.asyncio
async def test_delete_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Temp"})
    tid = res.json()["id"]

    res = await user_client.delete(f"/api/tenants/{tid}")
    assert res.status_code == 200

    res = await user_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 404


# ── Member Management ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invite_member(user_client, second_user):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    res = await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )
    assert res.status_code == 200

    res = await user_client.get(f"/api/tenants/{tid}")
    assert len(res.json()["members"]) == 2


@pytest.mark.asyncio
async def test_invited_member_can_see_tenant(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await second_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 200
    assert res.json()["name"] == "Team"


@pytest.mark.asyncio
async def test_update_member_role(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await user_client.patch(
        f"/api/tenants/{tid}/members/{second_user.id}",
        json={"role": "admin"},
    )
    assert res.status_code == 200

    res = await user_client.get(f"/api/tenants/{tid}")
    member = [m for m in res.json()["members"] if m["user_id"] == second_user.id][0]
    assert member["role"] == "admin"


@pytest.mark.asyncio
async def test_remove_member(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await user_client.delete(f"/api/tenants/{tid}/members/{second_user.id}")
    assert res.status_code == 200

    res = await second_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_member_cannot_invite(user_client, second_user, second_client, third_user):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await second_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user3@test.com", "role": "member"},
    )
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_member_cannot_delete_tenant(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await second_client.delete(f"/api/tenants/{tid}")
    assert res.status_code == 403


@pytest.mark.asyncio
async def test_self_leave(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    res = await second_client.delete(f"/api/tenants/{tid}/members/{second_user.id}")
    assert res.status_code == 200

    res = await second_client.get(f"/api/tenants/{tid}")
    assert res.status_code == 404


# ── Switch Tenant ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_switch_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    res = await user_client.post(f"/api/tenants/{tid}/switch")
    assert res.status_code == 200

    res = await user_client.get("/api/auth/me")
    assert res.json()["active_tenant_id"] == tid
    assert res.json()["active_tenant"]["name"] == "Team"


@pytest.mark.asyncio
async def test_clear_active_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post("/api/tenants/clear")
    assert res.status_code == 200

    res = await user_client.get("/api/auth/me")
    assert res.json()["active_tenant_id"] is None


@pytest.mark.asyncio
async def test_non_member_cannot_switch(user_client, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    res = await second_client.post(f"/api/tenants/{tid}/switch")
    assert res.status_code == 403


# ── Tenant Project Sharing ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_project_created_with_active_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(f"/api/tenants/{tid}/switch")

    res = await user_client.post(
        "/api/projects", json={"name": "Shared Project", "description": "desc"}
    )
    assert res.status_code == 200
    assert res.json()["tenant_id"] == tid


@pytest.mark.asyncio
async def test_personal_project_no_tenant(user_client):
    res = await user_client.post(
        "/api/projects", json={"name": "My Project", "description": "desc"}
    )
    assert res.status_code == 200
    assert res.json()["tenant_id"] is None


@pytest.mark.asyncio
async def test_tenant_member_can_access_project(
    user_client, second_user, second_client
):
    # Create tenant and invite member
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )

    # Switch to tenant and create project
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "Team Project", "description": "shared"}
    )
    project_id = res.json()["id"]

    # Member can access the project
    res = await second_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 200
    assert res.json()["name"] == "Team Project"


@pytest.mark.asyncio
async def test_non_member_cannot_access_tenant_project(
    user_client, second_client
):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(f"/api/tenants/{tid}/switch")

    res = await user_client.post(
        "/api/projects", json={"name": "Team Project", "description": "secret"}
    )
    project_id = res.json()["id"]

    res = await second_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_tenant_member_sees_tenant_projects_in_list(
    user_client, second_user, second_client
):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    await user_client.post(
        "/api/projects", json={"name": "Team Project", "description": "desc"}
    )

    # With no scope, second_client sees only personal projects (none)
    res = await second_client.get("/api/projects")
    assert len(res.json()["projects"]) == 0

    # With tenant_id filter, second_client sees the team project
    res = await second_client.get(f"/api/projects?tenant_id={tid}")
    projects = res.json()["projects"]
    assert len(projects) == 1
    assert projects[0]["name"] == "Team Project"

    # With scope=all, second_client also sees the team project
    res = await second_client.get("/api/projects?scope=all")
    projects = res.json()["projects"]
    assert any(p["name"] == "Team Project" for p in projects)


# ── Viewer Role ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_viewer_can_read_project(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "viewer"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "View Only", "description": "desc"}
    )
    project_id = res.json()["id"]

    res = await second_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_viewer_cannot_update_project(user_client, second_user, second_client):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "viewer"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "View Only", "description": "desc"}
    )
    project_id = res.json()["id"]

    res = await second_client.patch(
        f"/api/projects/{project_id}",
        json={"name": "Hacked"},
    )
    assert res.status_code == 404


# ── Job Sharing ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_share_job_with_tenant(user_client, second_user, second_client, db):
    # Create tenant, add member, switch, create project
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "Team Proj", "description": "d"}
    )
    project_id = res.json()["id"]

    # Create a job directly in DB
    job = JobRecord(
        id="job-share-test",
        user_id="user-1",
        project_id=project_id,
        source_type="youtube",
        status="complete",
        shared_with_tenant=False,
    )
    db.add(job)
    await db.commit()

    # With new behavior, member can see all jobs in tenant projects automatically
    res = await second_client.get("/api/jobs/job-share-test")
    assert res.status_code == 200

    # Owner can still call share endpoint (now a no-op since everything is auto-shared)
    res = await user_client.post("/api/jobs/job-share-test/share")
    assert res.status_code == 200

    # Member can still see it (no change)
    res = await second_client.get("/api/jobs/job-share-test")
    assert res.status_code == 200
    assert res.json()["shared_with_tenant"] is True


@pytest.mark.asyncio
async def test_unshare_job(user_client, second_user, second_client, db):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "Team Proj", "description": "d"}
    )
    project_id = res.json()["id"]

    job = JobRecord(
        id="job-unshare",
        user_id="user-1",
        project_id=project_id,
        source_type="youtube",
        status="complete",
        shared_with_tenant=True,
    )
    db.add(job)
    await db.commit()

    # Member can see job (all tenant jobs are auto-visible)
    res = await second_client.get("/api/jobs/job-unshare")
    assert res.status_code == 200

    # Owner can call unshare endpoint
    res = await user_client.post("/api/jobs/job-unshare/unshare")
    assert res.status_code == 200

    # With new behavior, member can still see it (all tenant jobs remain visible)
    res = await second_client.get("/api/jobs/job-unshare")
    assert res.status_code == 200


@pytest.mark.asyncio
async def test_non_owner_cannot_share_job(user_client, second_user, second_client, db):
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "member"},
    )
    await user_client.post(f"/api/tenants/{tid}/switch")
    res = await user_client.post(
        "/api/projects", json={"name": "Team Proj", "description": "d"}
    )
    project_id = res.json()["id"]

    job = JobRecord(
        id="job-noauth",
        user_id="user-1",
        project_id=project_id,
        source_type="youtube",
        status="complete",
        shared_with_tenant=False,
    )
    db.add(job)
    await db.commit()

    # Member tries to share — should fail
    res = await second_client.post("/api/jobs/job-noauth/share")
    assert res.status_code in (403, 404)


# ── /me endpoint tenant info ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_me_includes_tenants(user_client):
    await user_client.post("/api/tenants", json={"name": "Team A"})
    await user_client.post("/api/tenants", json={"name": "Team B"})

    res = await user_client.get("/api/auth/me")
    data = res.json()
    assert "tenants" in data
    assert len(data["tenants"]) == 2
    names = {t["name"] for t in data["tenants"]}
    assert names == {"Team A", "Team B"}
    for t in data["tenants"]:
        assert t["role"] == "owner"


@pytest.mark.asyncio
async def test_me_active_tenant(user_client):
    res = await user_client.post("/api/tenants", json={"name": "Active Team"})
    tid = res.json()["id"]
    await user_client.post(f"/api/tenants/{tid}/switch")

    res = await user_client.get("/api/auth/me")
    data = res.json()
    assert data["active_tenant_id"] == tid
    assert data["active_tenant"]["id"] == tid
    assert data["active_tenant"]["name"] == "Active Team"


# ── Personal mode still works ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_personal_project_unchanged(user_client, second_client):
    # No tenant switched — project is personal
    res = await user_client.post(
        "/api/projects", json={"name": "Personal", "description": "mine"}
    )
    assert res.status_code == 200
    project_id = res.json()["id"]
    assert res.json()["tenant_id"] is None

    # Owner can access
    res = await user_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 200

    # Other user cannot
    res = await second_client.get(f"/api/projects/{project_id}")
    assert res.status_code == 404


# ── Admin role checks ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_admin_can_manage_tenant(user_client, second_user, second_client):
    """Admin (tenant admin, not site admin) can invite members."""
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    # Add user2 as admin
    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "admin"},
    )

    # Admin (user2) can rename
    res = await second_client.patch(f"/api/tenants/{tid}", json={"name": "Renamed"})
    assert res.status_code == 200
    assert res.json()["name"] == "Renamed"


@pytest.mark.asyncio
async def test_admin_cannot_delete_tenant(user_client, second_user, second_client):
    """Only owner can delete a tenant, not admin."""
    res = await user_client.post("/api/tenants", json={"name": "Team"})
    tid = res.json()["id"]

    await user_client.post(
        f"/api/tenants/{tid}/members",
        json={"email": "user2@test.com", "role": "admin"},
    )

    res = await second_client.delete(f"/api/tenants/{tid}")
    assert res.status_code == 403
