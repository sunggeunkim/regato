"""What a pipeline run's own database traffic is allowed to cost.

A run talks to the jobs table far more often than any request does, and it does
it in the smallest possible pieces: a status transition, a percentage, a
message, a stage timing. A 20-clip job is around a hundred of those. Three
shapes here used to charge a read for a write.

* Every one of those writes went through ``update_job``, which fetched the
  whole row to mutate it in Python - two round trips and every column of the
  job, including ``scene_data``, to set an integer.
* The run reads a job's settings once at the start, and it used ``get_job``:
  the whole graph, six queries, pulling every clip and every export of a job
  that a retry has already finished.
* The download stage auto-fills a job's title from the video, and it asked for
  that same whole graph to look at one column before writing it.

These tests pin the shapes rather than a millisecond count. Measured on real
PostgreSQL 16 against a 20-clip, 80-export, 400-scene job: a progress write
2.50 ms and 2 statements against 1.69 ms and 1, reading the settings 9.06 ms
and 6 statements against 1.47 ms and 1, and the title auto-fill 10.75 ms and 8
statements against 1.56 ms and 1.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import MissingGreenlet

from app.db_models import JobRecord, Project, Tenant
from app.job_repository import get_job_config, set_title_if_empty, update_job
from tests.test_job_access_row import _Queries, _seed_job


def _writes(q: _Queries) -> list[str]:
    return [s for s in q.statements if s.lstrip().upper().startswith("UPDATE JOBS")]


# ---------- a progress write is one statement ----------

@pytest.mark.asyncio
async def test_a_progress_write_does_not_read_the_job_first(db):
    await _seed_job(db, "write-job", clips=3, scenes=50)
    db.expunge_all()

    with _Queries() as q:
        await update_job(db, "write-job", progress_percent=42, progress_message="cropping")
        await db.commit()

    assert q.job_reads == [], q.job_reads
    assert len(_writes(q)) == 1, q.statements


@pytest.mark.asyncio
async def test_a_progress_write_lands(db):
    await _seed_job(db, "landing-job")
    db.expunge_all()

    await update_job(db, "landing-job", status="cropping", progress_percent=55)
    await db.commit()

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "landing-job"))).scalar_one()
    assert (job.status, job.progress_percent) == ("cropping", 55)


@pytest.mark.asyncio
async def test_a_job_already_loaded_here_sees_the_write(db):
    """The route handlers fetch a job, update it and then serialise it.

    Without ``synchronize_session="evaluate"`` the loaded instance would keep
    the value it was fetched with and the response would report the old one.
    """
    await _seed_job(db, "loaded-job")
    job = (await db.execute(select(JobRecord).where(JobRecord.id == "loaded-job"))).scalar_one()
    assert job.title == "A job"

    with _Queries() as q:
        await update_job(db, "loaded-job", title="Renamed")

    assert job.title == "Renamed"
    # "evaluate" works it out in Python; a fall back to "fetch" would have read
    # the row back, which is the statement this whole change removes.
    assert q.job_reads == [], q.job_reads


@pytest.mark.asyncio
async def test_writing_nothing_runs_no_statement(db):
    await _seed_job(db, "empty-write-job")

    with _Queries() as q:
        await update_job(db, "empty-write-job")

    assert q.statements == []


@pytest.mark.asyncio
async def test_writing_to_an_unknown_job_is_not_an_error(db):
    await update_job(db, "no-such-job", status="failed")
    await db.commit()


# ---------- a run reads its settings without the graph ----------

@pytest.mark.asyncio
async def test_reading_a_jobs_settings_does_not_load_its_clips(db):
    await _seed_job(db, "config-job", clips=20, scenes=200)
    db.expunge_all()

    with _Queries() as q:
        job = await get_job_config(db, "config-job")

    assert job is not None
    assert len(q.statements) == 1, q.statements
    assert not q.loads_clips(), q.statements


@pytest.mark.asyncio
async def test_a_config_row_carries_the_settings_a_run_reads(db):
    db.add(Tenant(id="cfg-tenant", name="T"))
    await db.flush()
    db.add(Project(id="cfg-project", name="P", user_id="user-1", tenant_id="cfg-tenant"))
    await db.flush()
    await _seed_job(db, "settings-job")
    await update_job(
        db,
        "settings-job",
        project_id="cfg-project",
        platforms="instagram,tiktok",
        mode="story",
        user_prompt="be funny",
        caption_style='{"disabled": true}',
        force_transcribe=True,
    )
    await db.commit()
    db.expunge_all()

    job = await get_job_config(db, "settings-job")

    assert job.platforms == "instagram,tiktok"
    assert job.mode == "story"
    assert job.user_prompt == "be funny"
    assert job.caption_style == '{"disabled": true}'
    assert job.force_transcribe is True
    # The tenant anything filed on this job's behalf may be visible to.
    assert job.project.tenant_id == "cfg-tenant"


@pytest.mark.asyncio
async def test_a_config_row_has_no_clips(db):
    """The graph is what this fetch drops - reading it raises rather than
    silently issuing five more queries."""
    await _seed_job(db, "graphless-job", clips=3)
    db.expunge_all()

    job = await get_job_config(db, "graphless-job")

    with pytest.raises(MissingGreenlet):
        _ = job.clips


@pytest.mark.asyncio
async def test_a_job_with_no_project_still_reads(db):
    await _seed_job(db, "projectless-job")
    db.expunge_all()

    job = await get_job_config(db, "projectless-job")

    assert job.project is None


# ---------- the title auto-fill asks the database to decide ----------

@pytest.mark.asyncio
async def test_an_empty_title_is_filled_in_one_statement(db):
    await _seed_job(db, "untitled-job", clips=5)
    await update_job(db, "untitled-job", title="")
    await db.commit()
    db.expunge_all()

    with _Queries() as q:
        await set_title_if_empty(db, "untitled-job", "The video's own name")
        await db.commit()

    assert q.job_reads == [], q.job_reads
    assert len(_writes(q)) == 1, q.statements

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "untitled-job"))).scalar_one()
    assert job.title == "The video's own name"


@pytest.mark.asyncio
async def test_a_title_nobody_set_at_all_is_filled(db):
    await _seed_job(db, "null-title-job")
    await update_job(db, "null-title-job", title=None)
    await db.commit()
    db.expunge_all()

    await set_title_if_empty(db, "null-title-job", "From the video")
    await db.commit()

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "null-title-job"))).scalar_one()
    assert job.title == "From the video"


@pytest.mark.asyncio
async def test_a_title_the_user_typed_is_left_alone(db):
    await _seed_job(db, "titled-job")
    db.expunge_all()

    await set_title_if_empty(db, "titled-job", "From the video")
    await db.commit()

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "titled-job"))).scalar_one()
    assert job.title == "A job"


# ---------- the stage that does it ----------

class _NoStorage:
    """A store holding nothing, so the stage really downloads."""

    def download(self, key, destination):
        return False

    def upload(self, source, key):
        return None


async def _run_download_stage(db, job_id, tmp_path, *, video_title):
    """Drive the download stage against the real test database."""
    from types import SimpleNamespace

    from app.services.pipeline import DownloadStage, PipelineContext, PipelineDeps
    from tests.conftest import TestSessionLocal

    def download_video(source, video_path, job_id):
        video_path.write_bytes(b"downloaded video")
        return video_path, video_title, 16

    async def run_in_thread(fn, *args):
        return fn(*args)

    deps = PipelineDeps(
        downloader=SimpleNamespace(download_video=download_video),
        transcriber=None, analyzer=None, cropper=None,
        captioner=None, audio_mixer=None, overlay=None, exporter=None, merger=None,
        run_in_thread=run_in_thread,
        run_transcription_in_thread=run_in_thread,
        storage_backend_factory=lambda: _NoStorage(),
        session_maker=TestSessionLocal,
        publish=lambda *a, **k: None,
        data_dir=tmp_path,
    )
    ctx = PipelineContext.for_job(job_id, "https://example.com/v", deps)
    await DownloadStage().run(ctx)


@pytest.mark.asyncio
async def test_the_download_stage_titles_a_job_without_loading_it(db, tmp_path):
    await _seed_job(db, "stage-job", clips=10, scenes=100)
    await update_job(db, "stage-job", title="")
    await db.commit()
    db.expunge_all()

    with _Queries() as q:
        await _run_download_stage(db, "stage-job", tmp_path, video_title="How to fold a shirt")

    assert q.job_reads == [], q.job_reads
    assert not q.loads_clips(), q.statements

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "stage-job"))).scalar_one()
    assert job.title == "How to fold a shirt"


@pytest.mark.asyncio
async def test_the_download_stage_keeps_the_title_the_user_typed(db, tmp_path):
    await _seed_job(db, "kept-title-job")
    db.expunge_all()

    await _run_download_stage(db, "kept-title-job", tmp_path, video_title="Whatever YouTube says")

    job = (await db.execute(select(JobRecord).where(JobRecord.id == "kept-title-job"))).scalar_one()
    assert job.title == "A job"
