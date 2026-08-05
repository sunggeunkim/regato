"""What looking at a job's scenes is allowed to cost.

Scene data is the largest thing a job record holds: a detected hour of video is
hundreds of scenes, each with its times and a transcript excerpt, and the whole
array lives in one TEXT column. Two places used to pay for all of it without
wanting it.

* ``GET /api/jobs/{id}/scenes`` - the picker's own endpoint, the one caller
  that does want the scenes - fetched the *whole job graph* to read that one
  column: every clip, every export of every clip, the tags, the project, the
  prompt version and the creator, six extra queries thrown away before the
  response was written. It now asks for a **scene row**: the three columns the
  access decision reads plus ``scene_data``, and nothing else.
* ``GET /api/jobs/{id}`` - a job's own page - shipped the entire array so the
  page could print "(N detected)" next to a button, and the picker behind that
  button fetched the scenes again when it opened. It now reports
  ``scene_count`` and leaves the scenes to the endpoint that serves them.

The tests pin the query shape and the payload shape, because those are the
reasons for the cost, rather than a millisecond count that varies by machine.
"""

import json
import os
import threading

import pytest
from sqlalchemy.exc import MissingGreenlet

from app.config import settings
from tests.test_job_access_row import _Queries, _scene, _seed_job


def _write_thumbnails(job_id: str, indices) -> None:
    scenes_dir = settings.data_dir / "jobs" / job_id / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    for i in indices:
        (scenes_dir / f"scene_{i:03d}.jpg").write_bytes(b"jpeg bytes")


@pytest.mark.asyncio
async def test_listing_scenes_does_not_load_the_job_graph(user_client, db):
    await _seed_job(db, "picker-job", clips=20, scenes=200)

    with _Queries() as q:
        res = await user_client.get("/api/jobs/picker-job/scenes")

    assert res.status_code == 200
    assert len(res.json()["scenes"]) == 200
    assert len(q.job_reads) == 1, q.job_reads
    assert not q.loads_clips(), q.statements


@pytest.mark.asyncio
async def test_a_scene_row_carries_the_scenes_and_the_access_columns_only(db):
    """The row is for this one endpoint - reading the job off it raises."""
    from app.job_repository import get_job_scenes

    await _seed_job(db, "row-job", clips=1, scenes=5)
    db.expunge_all()

    job = await get_job_scenes(db, "row-job")

    assert job is not None
    assert job.id == "row-job"
    assert job.user_id == "user-1"
    assert job.project_id is None
    assert len(json.loads(job.scene_data)) == 5
    with pytest.raises(MissingGreenlet):
        job.title
    with pytest.raises(MissingGreenlet):
        job.clips


@pytest.mark.asyncio
async def test_a_scene_row_still_refuses_someone_elses_job(user_client, db, admin_user):
    """Slimming the fetch must not slim the decision."""
    await _seed_job(db, "not-yours", scenes=3, user_id=admin_user.id)

    res = await user_client.get("/api/jobs/not-yours/scenes")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_a_job_with_no_scenes_says_so(user_client, db):
    await _seed_job(db, "sceneless", clips=1)

    res = await user_client.get("/api/jobs/sceneless/scenes")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_only_the_scenes_with_a_thumbnail_advertise_one(user_client, db):
    """One listing of the directory has to give the same answer per scene that
    a stat per scene did."""
    await _seed_job(db, "thumbs-job", scenes=5)
    _write_thumbnails("thumbs-job", [0, 2, 4])

    res = await user_client.get("/api/jobs/thumbs-job/scenes")
    assert res.status_code == 200
    urls = [s["thumbnail_url"] for s in res.json()["scenes"]]

    assert urls[0] == "/api/jobs/thumbs-job/scenes/0/thumbnail"
    assert urls[2] == "/api/jobs/thumbs-job/scenes/2/thumbnail"
    assert urls[4] == "/api/jobs/thumbs-job/scenes/4/thumbnail"
    assert urls[1] is None
    assert urls[3] is None


@pytest.mark.asyncio
async def test_the_scenes_directory_is_read_once_and_off_the_loop(
    user_client, db, monkeypatch
):
    """A stat per scene is a disk hit per scene taken on the event loop, and a
    detected hour of video runs to hundreds of them."""
    await _seed_job(db, "scan-job", scenes=60)
    _write_thumbnails("scan-job", range(60))

    calls: list[str] = []
    real_listdir = os.listdir

    def spy(path):
        calls.append(threading.current_thread().name)
        return real_listdir(path)

    monkeypatch.setattr(os, "listdir", spy)

    res = await user_client.get("/api/jobs/scan-job/scenes")

    assert res.status_code == 200
    assert len(calls) == 1, calls
    assert "MainThread" not in calls, calls


@pytest.mark.asyncio
async def test_a_jobs_page_reports_the_scene_count_not_the_scenes(user_client, db):
    await _seed_job(db, "count-job", clips=2, scenes=400)

    res = await user_client.get("/api/jobs/count-job")
    assert res.status_code == 200
    job = res.json()

    assert job["scene_count"] == 400
    assert "scene_data" not in job
    # The scenes are the bulk of a scene-mode job's record: shipping them made
    # the page's response an order of magnitude bigger than the page it draws.
    assert len(res.content) < 30_000, len(res.content)


@pytest.mark.asyncio
async def test_a_job_with_no_scene_data_counts_zero(user_client, db):
    await _seed_job(db, "no-scenes", clips=1)

    res = await user_client.get("/api/jobs/no-scenes")
    assert res.status_code == 200
    assert res.json()["scene_count"] == 0


@pytest.mark.asyncio
async def test_the_count_is_the_number_the_picker_will_show(user_client, db):
    """The page's number and the picker's list have to agree - they are two
    reads of the same column and nothing keeps them in step but that."""
    await _seed_job(db, "agree-job", scenes=7)

    page = await user_client.get("/api/jobs/agree-job")
    picker = await user_client.get("/api/jobs/agree-job/scenes")

    assert page.json()["scene_count"] == len(picker.json()["scenes"]) == 7


@pytest.mark.asyncio
async def test_a_freshly_detected_scene_shows_up_in_both(user_client, db):
    """A detect run rewrites the column, and both reads follow it."""
    from app.job_repository import update_job

    await _seed_job(db, "redetect-job", scenes=2)
    await update_job(db, "redetect-job", scene_data=json.dumps([_scene(i) for i in range(9)]))
    await db.commit()

    page = await user_client.get("/api/jobs/redetect-job")
    picker = await user_client.get("/api/jobs/redetect-job/scenes")

    assert page.json()["scene_count"] == 9
    assert len(picker.json()["scenes"]) == 9
