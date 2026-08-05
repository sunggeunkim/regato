"""What a list of jobs is allowed to cost.

``GET /api/jobs`` used to answer with the full job record of every job on the
page - every clip, every export of every clip, and the whole scene array a
scene-mode job stores. A dashboard card reads a title, a status, a time, a
project, some tags and one number: how many clips. Everything else was fetched
from the database, serialised to JSON, sent, and thrown away.

These tests pin the shape rather than a byte count, because the shape is the
reason for the size: the clips are counted in SQL, and the heavy JSON columns
are never read at all.
"""

import json

import pytest
from sqlalchemy import event

from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project


def _scene(index: int) -> dict:
    return {
        "index": index,
        "start_time": index * 4.0,
        "end_time": index * 4.0 + 4.0,
        "duration": 4.0,
        "thumbnail_url": f"/api/jobs/scene-heavy/scenes/{index}/thumbnail",
        "description": "some words spoken during this scene " * 6,
    }


async def _seed_job(db, job_id: str, *, clips: int = 0, scenes: int = 0, **kwargs):
    kwargs.setdefault("status", "complete")
    job = JobRecord(
        id=job_id,
        user_id="user-1",
        source_type="youtube",
        scene_data=json.dumps([_scene(i) for i in range(scenes)]) if scenes else None,
        **kwargs,
    )
    db.add(job)
    for index in range(clips):
        clip = ClipRecord(
            id=f"{job_id}-clip-{index}",
            job_id=job_id,
            index=index,
            title=f"Clip {index}",
            description="a description of this clip " * 8,
            reasoning="why this clip was chosen " * 8,
            start_time=index * 30.0,
            end_time=index * 30.0 + 25.0,
            duration=25.0,
            virality_score=7,
            preview_url=f"/api/clips/{job_id}/clip_{index}_preview.mp4",
        )
        db.add(clip)
        for platform in ("instagram", "youtube", "tiktok"):
            db.add(
                ClipExportRecord(
                    id=f"{job_id}-clip-{index}-{platform}",
                    clip_id=clip.id,
                    platform=platform,
                    filename=f"clip_{index}_{platform}.mp4",
                    file_size_bytes=12_345_678,
                    download_url=f"/api/clips/{job_id}/clip_{index}_{platform}.mp4",
                )
            )
    await db.commit()
    return job


@pytest.mark.asyncio
async def test_list_reports_a_clip_count_not_the_clips(user_client, db):
    await _seed_job(db, "counted-job", clips=3)

    res = await user_client.get("/api/jobs")
    assert res.status_code == 200
    job = next(j for j in res.json()["jobs"] if j["id"] == "counted-job")

    assert job["clip_count"] == 3
    assert "clips" not in job
    assert "exports" not in json.dumps(job)


@pytest.mark.asyncio
async def test_list_omits_a_jobs_scene_data(user_client, db):
    await _seed_job(db, "scene-heavy", mode="scene", scenes=50)

    res = await user_client.get("/api/jobs")
    job = next(j for j in res.json()["jobs"] if j["id"] == "scene-heavy")

    assert "scene_data" not in job
    assert "thumbnail_url" not in json.dumps(job)


@pytest.mark.asyncio
async def test_list_still_carries_what_a_card_shows(user_client, db):
    project = Project(id="card-proj", user_id="user-1", name="Card Project")
    db.add(project)
    await db.commit()
    await _seed_job(
        db, "card-job", clips=1, project_id="card-proj", title="A job with a title"
    )

    res = await user_client.get("/api/jobs")
    job = next(j for j in res.json()["jobs"] if j["id"] == "card-job")

    assert job["title"] == "A job with a title"
    assert job["status"] == "complete"
    assert job["created_at"]
    assert job["source_type"] == "youtube"
    assert job["project"] == {"id": "card-proj", "name": "Card Project"}
    assert job["tags"] == []
    assert job["created_by"]["id"] == "user-1"
    assert job["clip_count"] == 1


@pytest.mark.asyncio
async def test_a_job_with_no_clips_counts_zero(user_client, db):
    await _seed_job(db, "empty-job", status="queued")

    res = await user_client.get("/api/jobs")
    job = next(j for j in res.json()["jobs"] if j["id"] == "empty-job")

    assert job["clip_count"] == 0


@pytest.mark.asyncio
async def test_listing_a_page_of_jobs_is_a_fixed_number_of_queries(user_client, db):
    """Counting clips in SQL must not become a query per job."""
    from tests.conftest import test_engine

    for i in range(6):
        await _seed_job(db, f"n1-job-{i}", clips=2)

    seen = []

    def record(conn, cursor, statement, params, context, executemany):
        seen.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", record)
    try:
        res = await user_client.get("/api/jobs")
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", record)

    assert res.status_code == 200
    assert len(res.json()["jobs"]) == 6
    # Session lookup, the user, the tenant-scope check, the page count, the page
    # itself, and one selectin per eager-loaded relationship. The point is that
    # none of it scales with the number of jobs on the page.
    assert len(seen) <= 10, seen
    # The clips are counted, never loaded - "count(clips.id)" is allowed, a
    # query that selects a clip's own columns is not.
    assert not any("clips.title" in s for s in seen), seen
    assert not any("FROM clip_exports" in s for s in seen), seen
    # The heavy JSON columns are left in the database rather than fetched and
    # dropped on the way out.
    page = next(s for s in seen if "FROM jobs" in s and "count(" not in s)
    for column in ("scene_data", "stage_timings", "manual_segments", "story_config"):
        assert column not in page, (column, page)


@pytest.mark.asyncio
async def test_the_job_detail_still_carries_everything(user_client, db):
    """The slimming is the list's alone - a job's own page is unchanged."""
    await _seed_job(db, "detail-job", clips=2, mode="scene", scenes=3)

    res = await user_client.get("/api/jobs/detail-job")
    assert res.status_code == 200
    job = res.json()

    assert len(job["clips"]) == 2
    assert len(job["clips"][0]["exports"]) == 3
    assert len(job["scene_data"]) == 3
