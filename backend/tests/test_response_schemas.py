"""Unit tests for the ORM->wire response schemas.

These assert that the from_record classmethods own the transforms (TEXT-column
JSON parsing, comma-split platforms, nested relations, sorted clips, pre-formatted
timestamps) so the route handlers no longer hand-roll dicts.
"""

import json
from datetime import datetime, timezone

import pytest
import pytest_asyncio

from app import clip_repository
from app.db_models import JobRecord, Project, Tag, User
from app.models import ClipOut, JobOut


@pytest_asyncio.fixture
async def job_world(db):
    user = User(id="u1", email="u1@t.com", name="U One", google_id="g1", role="approved")
    db.add_all([user, Project(id="p1", user_id="u1", name="Proj")])
    db.add(Tag(id="tag1", user_id="u1", name="fun", color="#abc"))
    db.add(JobRecord(
        id="job1",
        user_id="u1",
        project_id="p1",
        source_type="youtube",
        status="complete",
        platforms="instagram,youtube",
        mode="ai",
        caption_style=json.dumps({"font_size": "large"}),
        created_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
    ))
    await db.commit()
    await clip_repository.add_clip(db, "job1", {
        "index": 1, "title": "Second", "description": "", "start_time": 1.0,
        "end_time": 2.0, "duration": 1.0, "virality_score": 5, "reasoning": "r",
        "preview_url": "", "exports": [
            {"platform": "instagram", "filename": "a.mp4", "file_size_bytes": 9,
             "download_url": "/a"}
        ],
    })
    await clip_repository.add_clip(db, "job1", {
        "index": 0, "title": "First", "description": "", "start_time": 0.0,
        "end_time": 1.0, "duration": 1.0, "virality_score": 8, "reasoning": "r",
        "preview_url": "", "exports": [],
    })
    await db.commit()
    return db


async def _load(db):
    from app.job_repository import get_job
    return await get_job(db, "job1")


@pytest.mark.asyncio
async def test_jobout_transforms(job_world):
    job = await _load(job_world)
    data = JobOut.from_record(job).model_dump()
    assert data["id"] == "job1"
    # platforms: comma string -> list
    assert data["platforms"] == ["instagram", "youtube"]
    # TEXT JSON column parsed
    assert data["caption_style"] == {"font_size": "large"}
    assert data["audio_config"] is None
    # timestamp pre-formatted to isoformat string (SQLite returns naive datetimes)
    assert data["created_at"].startswith("2026-01-02T03:04:05")
    # nested relations
    assert data["created_by"] == {"id": "u1", "name": "U One", "email": "u1@t.com"}
    assert data["project"] == {"id": "p1", "name": "Proj"}
    assert data["tags"] == []  # job has no tags assigned


@pytest.mark.asyncio
async def test_jobout_clips_sorted_by_index(job_world):
    job = await _load(job_world)
    data = JobOut.from_record(job).model_dump()
    assert [c["index"] for c in data["clips"]] == [0, 1]
    assert data["clips"][0]["title"] == "First"
    assert data["clips"][1]["exports"][0]["platform"] == "instagram"


@pytest.mark.asyncio
async def test_clipout_shape(job_world):
    job = await _load(job_world)
    clip = sorted(job.clips, key=lambda c: c.index)[1]
    data = ClipOut.from_record(clip).model_dump()
    assert set(data) == {
        "id", "index", "title", "description", "start_time", "end_time",
        "duration", "virality_score", "reasoning", "preview_url", "poster_url",
        "clean_url", "segments", "exports",
    }
    assert data["exports"][0]["download_url"] == "/a"
