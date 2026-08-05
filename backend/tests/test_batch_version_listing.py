"""What a page of clip cards costs to ask for its versions.

Every clip card fetches its own clip's saved versions the moment it mounts, so
a job page of twenty clips used to send twenty requests. Each one paid the auth
check, the clip fetch and the access decision over again to read one small
document, and each one was a round trip of its own from the browser.

`GET /api/clips/versions?ids=...` answers the whole page at once: the clips
come back in three statements however long the list is, and the access decision
is made once per distinct project. What it still reads per clip is that clip's
own document, because each is its own object - those reads overlap, bounded.

These tests pin the prologue not being paid per clip, the answer matching what
the single-clip endpoint gives, and a clip that is not the caller's being
absent from the answer rather than taking the page down with it.
"""

import json

import pytest

from app.db_models import ClipRecord, JobRecord, Project
from tests.test_job_access_row import _Queries
from tests.test_version_listing_cost import (
    _RecordingStorage,
    recording_store,  # noqa: F401  (fixture)
)


async def _seed_job_with_clips(db, slug, *, clips, user_id="user-1"):
    """A finished job in a project, with `clips` rendered clips on it.

    The job is in a project because that is what makes the access check ask the
    database anything at all - a project-less job is decided from the job row.
    """
    project_id, job_id = f"{slug}-project", f"{slug}-job"
    db.add(Project(id=project_id, user_id=user_id, name="A project"))
    await db.flush()
    db.add(
        JobRecord(
            id=job_id,
            user_id=user_id,
            project_id=project_id,
            source_type="upload",
            status="complete",
            platforms="youtube",
        )
    )
    await db.flush()
    for index in range(clips):
        name = f"clip_{index:03d}"
        db.add(
            ClipRecord(
                id=f"{slug}-clip-{index}",
                job_id=job_id,
                index=index,
                title=f"Clip {index}",
                description="",
                start_time=index * 30.0,
                end_time=index * 30.0 + 25.0,
                duration=25.0,
                virality_score=7,
                reasoning="",
                artifact_name=name,
                edit_base_filename=f"{name}_cropped.mp4",
            )
        )
    await db.commit()
    return job_id


def _seed_store(rec, job_id, *, clips):
    """The objects a finished render of `clips` clips leaves behind."""
    for index in range(clips):
        name = f"clip_{index:03d}"
        rec._store[f"jobs/{job_id}/clips/{name}_captioned.mp4"] = b"v" * 1024
        rec._store[f"jobs/{job_id}/clips/{name}_cropped.mp4"] = b"v" * 1024
    rec._store[f"jobs/{job_id}/transcript.json"] = json.dumps(
        {"segments": [{"words": [{"text": "hi", "start": 1.0, "end": 1.4}]}]}
    ).encode()


@pytest.mark.asyncio
async def test_a_batch_costs_the_same_database_work_whatever_its_size(
    user_client, db, recording_store  # noqa: F811
):
    """The whole point: the prologue is a constant, not a rate."""
    await _seed_job_with_clips(db, "small", clips=20)
    await _seed_job_with_clips(db, "large", clips=20)
    _seed_store(recording_store, "small-job", clips=20)
    _seed_store(recording_store, "large-job", clips=20)

    with _Queries() as small:
        res = await user_client.get("/api/clips/versions?ids=small-clip-0")
    assert res.status_code == 200, res.text

    ids = ",".join(f"large-clip-{i}" for i in range(20))
    with _Queries() as large:
        res = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert res.status_code == 200, res.text
    assert len(res.json()["clips"]) == 20

    assert len(large.statements) == len(small.statements), (
        len(small.statements),
        len(large.statements),
        large.statements,
    )


@pytest.mark.asyncio
async def test_a_batch_costs_far_less_than_asking_clip_by_clip(
    user_client, db, recording_store  # noqa: F811
):
    """Twenty cards asking one at a time against one card asking for twenty."""
    await _seed_job_with_clips(db, "onebyone", clips=20)
    await _seed_job_with_clips(db, "asbatch", clips=20)
    _seed_store(recording_store, "onebyone-job", clips=20)
    _seed_store(recording_store, "asbatch-job", clips=20)

    with _Queries() as singly:
        for i in range(20):
            res = await user_client.get(f"/api/clips/onebyone-clip-{i}/versions")
            assert res.status_code == 200, res.text

    ids = ",".join(f"asbatch-clip-{i}" for i in range(20))
    with _Queries() as batched:
        res = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert res.status_code == 200, res.text

    assert len(batched.statements) * 4 < len(singly.statements), (
        len(singly.statements),
        len(batched.statements),
    )


@pytest.mark.asyncio
async def test_a_batch_answers_what_the_single_clip_endpoint_answers(
    user_client, db, recording_store  # noqa: F811
):
    """Same clip, same answer, whichever way it is asked for."""
    await _seed_job_with_clips(db, "agree", clips=2)
    _seed_store(recording_store, "agree-job", clips=2)

    singly = await user_client.get("/api/clips/agree-clip-0/versions")
    assert singly.status_code == 200, singly.text

    res = await user_client.get("/api/clips/versions?ids=agree-clip-0,agree-clip-1")
    assert res.status_code == 200, res.text
    batched = res.json()["clips"]

    assert batched["agree-clip-0"] == singly.json()
    assert batched["agree-clip-0"]["active_version"] == "Original"
    assert batched["agree-clip-1"]["versions"][0]["captioned_filename"] == (
        "clip_001_captioned.mp4"
    )


@pytest.mark.asyncio
async def test_a_batch_migrates_each_clips_original_once(
    user_client, db, recording_store  # noqa: F811
):
    """The migration is a first-ask side effect, not a per-ask one."""
    await _seed_job_with_clips(db, "once", clips=3)
    _seed_store(recording_store, "once-job", clips=3)

    ids = ",".join(f"once-clip-{i}" for i in range(3))
    first = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert first.status_code == 200, first.text
    uploads_after_first = len(recording_store.keys_by("upload"))
    assert uploads_after_first > 0

    second = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    assert len(recording_store.keys_by("upload")) == uploads_after_first


@pytest.mark.asyncio
async def test_a_clip_that_is_not_the_callers_is_absent_rather_than_fatal(
    user_client, db, recording_store  # noqa: F811
):
    """Absent is absent - somebody else's clip and a clip that never existed
    read the same way, and neither takes the rest of the page down."""
    await _seed_job_with_clips(db, "mine", clips=1)
    await _seed_job_with_clips(db, "theirs", clips=1, user_id="someone-else")
    _seed_store(recording_store, "mine-job", clips=1)
    _seed_store(recording_store, "theirs-job", clips=1)

    res = await user_client.get(
        "/api/clips/versions?ids=mine-clip-0,theirs-clip-0,no-such-clip"
    )
    assert res.status_code == 200, res.text
    assert list(res.json()["clips"]) == ["mine-clip-0"]


@pytest.mark.asyncio
async def test_a_batch_naming_nothing_or_too_much_is_refused(user_client, db):
    empty = await user_client.get("/api/clips/versions?ids=")
    assert empty.status_code == 400

    too_many = await user_client.get(
        "/api/clips/versions?ids=" + ",".join(f"c{i}" for i in range(201))
    )
    assert too_many.status_code == 400


@pytest.mark.asyncio
async def test_a_batch_needs_an_approved_caller(anon_client, pending_client, db):
    for client in (anon_client, pending_client):
        res = await client.get("/api/clips/versions?ids=whatever")
        assert res.status_code in (401, 403), res.text


@pytest.mark.asyncio
async def test_a_clip_named_twice_is_answered_once(
    user_client, db, recording_store  # noqa: F811
):
    await _seed_job_with_clips(db, "dupe", clips=1)
    _seed_store(recording_store, "dupe-job", clips=1)

    res = await user_client.get("/api/clips/versions?ids=dupe-clip-0,dupe-clip-0")
    assert res.status_code == 200, res.text
    assert list(res.json()["clips"]) == ["dupe-clip-0"]


def test_the_recording_store_is_the_one_the_other_cost_tests_use():
    """A guard on the import above: these tests only mean something against a
    store that records what it moved."""
    assert hasattr(_RecordingStorage, "head")
