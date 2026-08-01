"""Naming a job whose source URL has been submitted before.

Submitting the same video again should read as another take of the same thing:
the original name, marked as a copy. What it must not do is build each new name
out of the previous one, because then the names grow every time.
"""

import pytest

from app.db_models import JobRecord


async def _project(client) -> str:
    res = await client.post("/api/projects", json={"name": "Titles"})
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


async def _create(client, project_id, url, *, prefix=None, title=None):
    data = {"youtube_url": url, "project_id": project_id, "mode": "ai"}
    if prefix is not None:
        data["title_prefix"] = prefix
    if title is not None:
        data["title"] = title
    res = await client.post("/api/jobs", data=data)
    assert res.status_code in (200, 201), res.text
    return res.json()


async def _title(db, job_id) -> str:
    return (await db.get(JobRecord, job_id)).title


URL = "https://youtube.com/watch?v=dup"


@pytest.mark.asyncio
async def test_a_second_job_on_the_same_url_is_the_original_name_marked_as_a_copy(
    user_client, db
):
    project_id = await _project(user_client)
    first = await _create(user_client, project_id, URL, prefix="Round2", title="Sermon")
    assert await _title(db, first["job_id"]) == "Round2 Sermon"

    second = await _create(user_client, project_id, URL, prefix="Round2")
    assert await _title(db, second["job_id"]) == "Copy - Round2 Sermon"


@pytest.mark.asyncio
async def test_further_copies_count_up_without_nesting(user_client, db):
    """Each copy is built from the original, so the names stay the same length
    rather than growing by a prefix every time."""
    project_id = await _project(user_client)
    await _create(user_client, project_id, URL, prefix="Round2", title="Sermon")
    await _create(user_client, project_id, URL, prefix="Round2")
    third = await _create(user_client, project_id, URL, prefix="Round2")

    title = await _title(db, third["job_id"])
    assert title == "Copy 2 - Round2 Sermon"
    assert title.count("Copy") == 1, f"copy markers nested: {title!r}"
    assert title.count("Round2") == 1, f"prefix applied twice: {title!r}"


@pytest.mark.asyncio
async def test_the_prefix_is_not_applied_twice_to_a_copy(user_client, db):
    project_id = await _project(user_client)
    await _create(user_client, project_id, URL, prefix="Round2", title="Sermon")
    second = await _create(user_client, project_id, URL, prefix="Round2")

    title = await _title(db, second["job_id"])
    assert not title.startswith("Round2 Copy"), (
        f"the prefix was applied on top of an already-prefixed title: {title!r}"
    )


@pytest.mark.asyncio
async def test_a_copy_without_a_prefix_keeps_the_original_name(user_client, db):
    project_id = await _project(user_client)
    await _create(user_client, project_id, URL, title="Sermon")
    second = await _create(user_client, project_id, URL)

    assert await _title(db, second["job_id"]) == "Copy - Sermon"


@pytest.mark.asyncio
async def test_an_explicit_title_is_still_respected(user_client, db):
    """Asking for a name by hand overrides the copy naming entirely."""
    project_id = await _project(user_client)
    await _create(user_client, project_id, URL, title="Sermon")
    second = await _create(user_client, project_id, URL, title="My own name")

    assert await _title(db, second["job_id"]) == "My own name"


@pytest.mark.asyncio
async def test_a_copy_of_a_still_unnamed_job_is_left_for_the_pipeline(user_client, db):
    """A YouTube job has no name until the download stage reads it from the
    video. Re-submitting the URL before that happens must not freeze a
    made-up name onto the copy: with nothing to copy from, the job is left
    unnamed so the pipeline names it the same way it names a first submission.
    """
    project_id = await _project(user_client)
    first = await _create(user_client, project_id, URL, prefix="Round2")
    assert await _title(db, first["job_id"]) is None

    second = await _create(user_client, project_id, URL, prefix="Round2")

    assert await _title(db, second["job_id"]) is None
    stored = await db.get(JobRecord, second["job_id"])
    assert stored.title_prefix == "Round2", (
        "the request's own prefix must survive so the pipeline can use it"
    )


@pytest.mark.asyncio
async def test_a_different_url_is_not_treated_as_a_copy(user_client, db):
    project_id = await _project(user_client)
    await _create(user_client, project_id, URL, title="Sermon")
    other = await _create(
        user_client, project_id, "https://youtube.com/watch?v=other", title="Different"
    )

    assert await _title(db, other["job_id"]) == "Different"
