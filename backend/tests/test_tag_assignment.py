import pytest

from app.db_models import JobRecord, Tag


@pytest.mark.asyncio
async def test_assign_tag_to_job(user_client, db):
    # Create a job
    job = JobRecord(id="tag-job-1", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    # Create a tag
    tag = Tag(id="tag-1", user_id="user-1", name="viral", color="#ef4444")
    db.add(tag)
    await db.commit()

    # Assign
    res = await user_client.post("/api/jobs/tag-job-1/tags", json={"tag_id": "tag-1"})
    assert res.status_code == 200

    # Verify via job detail
    res = await user_client.get("/api/jobs/tag-job-1")
    assert res.status_code == 200
    tags = res.json()["tags"]
    assert len(tags) == 1
    assert tags[0]["name"] == "viral"


@pytest.mark.asyncio
async def test_remove_tag_from_job(user_client, db):
    job = JobRecord(id="tag-job-2", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    tag = Tag(id="tag-2", user_id="user-1", name="remove-me")
    db.add(tag)
    await db.commit()

    # Assign then remove
    await user_client.post("/api/jobs/tag-job-2/tags", json={"tag_id": "tag-2"})
    res = await user_client.delete("/api/jobs/tag-job-2/tags/tag-2")
    assert res.status_code == 200

    # Verify removed
    res = await user_client.get("/api/jobs/tag-job-2")
    assert len(res.json()["tags"]) == 0


@pytest.mark.asyncio
async def test_assign_tag_to_nonexistent_job(user_client, db):
    tag = Tag(id="tag-3", user_id="user-1", name="orphan")
    db.add(tag)
    await db.commit()

    res = await user_client.post("/api/jobs/nonexistent/tags", json={"tag_id": "tag-3"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_assign_nonexistent_tag(user_client, db):
    job = JobRecord(id="tag-job-3", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.post("/api/jobs/tag-job-3/tags", json={"tag_id": "nonexistent"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_cannot_assign_other_users_tag(user_client, db):
    """User cannot assign a tag owned by another user."""
    job = JobRecord(id="tag-job-4", user_id="user-1", source_type="youtube", status="complete")
    db.add(job)
    # Tag owned by a different user
    tag = Tag(id="tag-other", user_id="other-user", name="not-mine")
    db.add(tag)
    await db.commit()

    res = await user_client.post("/api/jobs/tag-job-4/tags", json={"tag_id": "tag-other"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_cannot_assign_tag_to_other_users_job(user_client, db):
    """User cannot assign tags to jobs they don't own."""
    job = JobRecord(id="tag-job-5", user_id="other-user", source_type="youtube", status="complete")
    db.add(job)
    tag = Tag(id="tag-mine", user_id="user-1", name="mine")
    db.add(tag)
    await db.commit()

    res = await user_client.post("/api/jobs/tag-job-5/tags", json={"tag_id": "tag-mine"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_tag_assignment_requires_auth(anon_client):
    res = await anon_client.post("/api/jobs/any/tags", json={"tag_id": "any"})
    assert res.status_code == 401
