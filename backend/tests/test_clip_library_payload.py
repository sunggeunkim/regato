"""What a page of the clip library is allowed to cost.

A library card shows a clip and names the job it came from: the job's title, its
project, its tags. Nothing else. The page used to load the whole job record
behind every clip on it to print those three things - including ``scene_data``,
which on a scene-mode job runs to tens of kilobytes and on a page of twenty
clips from twenty different jobs runs to megabytes fetched and thrown away.

Splitting a clip had the same shape: it loaded a job's every clip and every
export of every clip to read one integer, the highest clip index, off the end.

These tests pin the shapes rather than byte counts, because the shape is the
reason for the size.
"""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import event
from sqlalchemy.exc import MissingGreenlet

from app import clip_repository
from app.db_models import ClipExportRecord, ClipRecord, JobRecord, Project, Tag, job_tags


def _scene(index: int) -> dict:
    return {
        "index": index,
        "start_time": index * 4.0,
        "end_time": index * 4.0 + 4.0,
        "duration": 4.0,
        "thumbnail_url": f"/api/jobs/x/scenes/{index}/thumbnail",
        "description": "some words spoken during this scene " * 6,
    }


async def _seed(db, job_id, *, clips=1, scenes=0, project_id=None, title="A job", user_id="user-1"):
    db.add(
        JobRecord(
            id=job_id,
            user_id=user_id,
            source_type="youtube",
            status="complete",
            title=title,
            project_id=project_id,
            scene_data=json.dumps([_scene(i) for i in range(scenes)]) if scenes else None,
        )
    )
    for index in range(clips):
        clip = ClipRecord(
            id=f"{job_id}-clip-{index}",
            job_id=job_id,
            index=index,
            title=f"Clip {index}",
            description="a description of this clip",
            start_time=index * 30.0,
            end_time=index * 30.0 + 25.0,
            duration=25.0,
            virality_score=7,
            reasoning="why this clip was chosen",
            preview_url=f"/api/clips/{job_id}/clip_{index}_preview.mp4",
        )
        db.add(clip)
        db.add(
            ClipExportRecord(
                id=f"{job_id}-exp-{index}",
                clip_id=clip.id,
                platform="instagram",
                filename=f"clip_{index}.mp4",
                file_size_bytes=1024,
                download_url=f"/api/clips/{job_id}/clip_{index}.mp4",
            )
        )
    await db.commit()


def _record_sql():
    from tests.conftest import test_engine

    seen: list[str] = []

    def record(conn, cursor, statement, params, context, executemany):
        seen.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", record)
    return seen, lambda: event.remove(test_engine.sync_engine, "before_cursor_execute", record)


@pytest.mark.asyncio
async def test_the_library_leaves_a_jobs_heavy_columns_in_the_database(user_client, db):
    await _seed(db, "lib-heavy", clips=2, scenes=40)

    seen, stop = _record_sql()
    try:
        res = await user_client.get("/api/clip-library")
    finally:
        stop()

    assert res.status_code == 200
    assert len(res.json()["clips"]) == 2
    job_query = next(
        s for s in seen if "FROM jobs" in s and "count(" not in s and "job_tags" not in s
    )
    for column in ("scene_data", "stage_timings", "manual_segments", "story_config", "user_prompt"):
        assert column not in job_query, (column, job_query)
    assert "thumbnail_url" not in res.text


@pytest.mark.asyncio
async def test_the_library_still_names_the_job_a_clip_came_from(user_client, db):
    db.add(Project(id="lib-proj", user_id="user-1", name="Library Project"))
    tag = Tag(id="lib-tag", user_id="user-1", name="funny", color="#ff0000")
    db.add(tag)
    await db.commit()
    await _seed(db, "lib-named", clips=1, project_id="lib-proj", title="The source job")
    await db.execute(job_tags.insert().values(job_id="lib-named", tag_id="lib-tag"))
    await db.commit()

    res = await user_client.get("/api/clip-library")
    clip = next(c for c in res.json()["clips"] if c["job_id"] == "lib-named")

    assert clip["job"]["id"] == "lib-named"
    assert clip["job"]["title"] == "The source job"
    assert clip["job"]["project"] == {"id": "lib-proj", "name": "Library Project"}
    assert clip["job"]["tags"] == [{"id": "lib-tag", "name": "funny", "color": "#ff0000"}]
    assert clip["exports"][0]["platform"] == "instagram"


@pytest.mark.asyncio
async def test_a_library_clips_job_carries_the_caption_columns_and_nothing_else(db):
    """The job behind a library clip is for the card's caption alone.

    Reading anything else off it raises in an async session rather than quietly
    issuing another query, so the mistake cannot hide behind a green test.
    """
    await _seed(db, "lib-row", clips=1, scenes=5)
    db.expunge_all()

    clips, _ = await clip_repository.search_clips(db, user_id="user-1", active_tenant_id=None)
    job = clips[0].job

    assert job.id == "lib-row"
    assert job.title == "A job"
    assert job.project_id is None
    with pytest.raises(MissingGreenlet):
        job.scene_data
    with pytest.raises(MissingGreenlet):
        job.status


@pytest.mark.asyncio
async def test_a_page_of_library_clips_is_a_fixed_number_of_queries(user_client, db):
    for i in range(6):
        await _seed(db, f"lib-n1-{i}", clips=1)

    seen, stop = _record_sql()
    try:
        res = await user_client.get("/api/clip-library")
    finally:
        stop()

    assert len(res.json()["clips"]) == 6
    # Session, user, the page count, the page, and one selectin per eager-loaded
    # relationship. None of it scales with the number of clips on the page.
    assert len(seen) <= 9, seen


def _mock_write_frame_thumbnail(video_path, timestamp, output_path, width=480):
    """Stands in for ffmpeg's still cut, and demands a real input the way it does."""
    from pathlib import Path as _Path
    assert _Path(video_path).exists(), f"no video to cut a still from: {video_path}"
    _Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    _Path(output_path).write_bytes(b"jpeg")
    return _Path(output_path)


def _stub_render():
    """The three ffmpeg stages a split runs, replaced with file writes."""

    def crop(source, start, end, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(f"[{start}-{end}]".encode())
        return output

    def merge(paths, output, transition="cut"):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"".join(p.read_bytes() for p in paths))
        return output

    def export(input_path, platform, output_path, max_duration=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(input_path.read_bytes())
        return output_path

    targets = {
        "app.services.cropper.crop_range_to_vertical": crop,
        "app.services.merger.merge_clips": merge,
        "app.services.exporter.export_for_platform": export,
        "app.services.ffmpeg_utils.write_frame_thumbnail": _mock_write_frame_thumbnail,
    }
    started = []
    for target, replacement in targets.items():
        p = patch(target, side_effect=replacement)
        p.start()
        started.append(p)
    return started


@pytest.mark.asyncio
async def test_splitting_a_clip_does_not_load_the_jobs_other_clips(user_client, db):
    """Split needs the highest clip index, which is a scalar, not a collection."""
    from app.config import settings

    await _seed(db, "split-cost", clips=8)
    job_dir = settings.data_dir / "jobs" / "split-cost"
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"src")

    patchers = _stub_render()
    seen, stop = _record_sql()
    try:
        res = await user_client.post(
            "/api/clips/split-cost-clip-0/split", json={"clip_offset": 12.0}
        )
    finally:
        stop()
        for p in patchers:
            p.stop()

    assert res.status_code == 200, res.text
    # The job has eight clips, 0 through 7, so a new half numbered 8 is proof the
    # scalar answered what walking the collection used to.
    assert sorted(c["index"] for c in res.json()["clips"]) == [0, 8]
    # `clips.job_id IN` is the job's whole clip collection arriving; the clip the
    # request is about is fetched by its own id, and its exports come with it.
    assert not any("clips.job_id IN" in s for s in seen), seen
    assert not any("FROM clip_exports" in s and "clip_id IN (?)" not in s for s in seen), seen
    assert any('max(clips."index")' in s or "max(clips.index)" in s for s in seen), seen


@pytest.mark.asyncio
async def test_max_clip_index_answers_for_a_job_with_and_without_clips(db):
    await _seed(db, "idx-none", clips=0)
    await _seed(db, "idx-some", clips=3)

    assert await clip_repository.max_clip_index(db, "idx-none") == -1
    assert await clip_repository.max_clip_index(db, "idx-some") == 2
    assert await clip_repository.max_clip_index(db, "no-such-job") == -1
