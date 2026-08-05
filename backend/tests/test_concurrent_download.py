"""One video, several jobs, all started at once: fetched once.

Each job's stored source video is filed under its own job id, so no job can see
any other's. That is fine for a retry - the same job finds its own file - and
useless for the two endpoints that ask for one video from several jobs in one
breath: an A/B test mints a job per prompt version, a batch may repeat a link,
and every one of them starts in the same instant. Before this they each pulled
the same several hundred megabytes across the internet.

These drive the real pipeline against a counting downloader that sleeps where
yt-dlp would work, through the real thread pool, because "the second job never
fetched anything" is only a claim about overlapping runs if they really do
overlap.

They also run against their own database file rather than the suite's shared
in-memory one. See ``runs_db``: two runs at once need two connections, and the
suite's default gives every session the same one.
"""

import asyncio
import time
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import worker
from app.database import Base
from app.db_models import Project, Tenant, User
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.services import source_download
from app.services.pipeline import run_pipeline
from tests.test_transcript_reuse import (
    YOUTUBE_KEY,
    YOUTUBE_URL,
    CountingTranscriber,
    _deps,
)

OTHER_URL = "https://www.youtube.com/watch?v=othervideoo"
OTHER_KEY = "youtube:othervideoo"


class CountingDownloader:
    """yt-dlp's shape, with the minutes replaced by a fraction of a second.

    The sleep is the point: it is what makes "the second job arrived while the
    first was still downloading" the case under test rather than a race. Each
    call writes bytes that name it, so a file can say which fetch it came from.
    """

    def __init__(self, seconds: float = 0.2, fail_first: bool = False):
        self.seconds = seconds
        self.fail_first = fail_first
        self.calls: list[str] = []
        # Which job made each call, in order. Which of two runs started at the
        # same instant reaches the download first is a race - both are waiting
        # on their own database round trips to get there - so a test about what
        # happens to the *second* one has to read the order rather than assume
        # it.
        self.jobs: list[str] = []

    def download_video(self, url: str, output_path: Path, job_id: str):
        self.calls.append(url)
        self.jobs.append(job_id)
        nth = len(self.calls)
        time.sleep(self.seconds)
        if self.fail_first and nth == 1:
            raise RuntimeError("the download fell over")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = f"video-bytes-{nth}".encode()
        output_path.write_bytes(payload)
        return output_path, f"Fake Title {nth}", len(payload)


@pytest_asyncio.fixture
async def runs_db(tmp_path):
    """A database that gives each concurrent run its own connection.

    The suite's default is SQLite in memory, which SQLAlchemy can only serve
    through a single connection shared by every session (``StaticPool`` - a
    memory database belongs to the connection that opened it). Two runs at once
    then share one transaction, and the first session to close rolls back
    whatever the other had written and not yet committed. Nothing a test about
    two concurrent runs reads back from the database can be trusted under that,
    however correct the code is.

    A file has no such restriction, so each session opens its own connection
    and the runs are as independent as they are in production.
    """
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}", poolclass=NullPool
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as db:
        db.add_all([
            User(id="alice", email="a@t.com", name="A", google_id="g-a", role="approved"),
            Tenant(id="t1", name="One"),
        ])
        await db.flush()
        db.add(Project(id="p_t1", user_id="alice", name="T1", tenant_id="t1"))
        await db.commit()
    try:
        yield maker
    finally:
        await engine.dispose()


async def _job(maker, job_id, *, source_key=YOUTUBE_KEY, source_url=YOUTUBE_URL):
    async with maker() as db:
        await create_job(
            db,
            job_id=job_id,
            user_id="alice",
            project_id="p_t1",
            source_type="youtube",
            source_url=source_url,
            source_key=source_key,
            platforms="instagram",
        )
        await db.commit()


async def _finished(maker, job_id):
    async with maker() as db:
        return await get_job(db, job_id)


def _run_deps(tmp_path, maker, downloader):
    """Deps that take a real thread for the download, the way production does."""
    return _deps(
        tmp_path,
        CountingTranscriber(),
        downloader=downloader,
        run_in_thread=worker.run_in_thread,
        session_maker=maker,
    )


def _download_messages(queue) -> list[str]:
    messages = []
    while not queue.empty():
        event = queue.get_nowait()
        if event["event"] == "progress" and event["data"].get("step") == "download":
            messages.append(event["data"]["message"])
    return messages


# ---- the pipeline, with the downloads really overlapping ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_two_jobs_about_one_video_started_together_download_once(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    downloader = CountingDownloader()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        run_pipeline("job-b", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
    )

    assert len(downloader.calls) == 1, "the same video was fetched twice"
    for job_id in ("job-a", "job-b"):
        job = await _finished(runs_db, job_id)
        assert job.status == "complete", f"pipeline failed: {job.error}"
        # Both jobs own a copy of the one fetch: everything downstream reads the
        # job's own file, and a job pointed at another job's file would lose its
        # source the moment that job was deleted.
        source = tmp_path / "jobs" / job_id / "source.mp4"
        assert source.read_bytes() == b"video-bytes-1"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_waiting_job_is_titled_from_the_download_it_waited_for(
    runs_db, tmp_path
):
    """The title comes off the video, so it cannot depend on who fetched it."""
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    downloader = CountingDownloader()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        run_pipeline("job-b", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
    )

    for job_id in ("job-a", "job-b"):
        assert (await _finished(runs_db, job_id)).title == "Fake Title 1"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_waiting_job_says_it_is_waiting_rather_than_downloading(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    downloader = CountingDownloader()
    queues = {job_id: event_bus.subscribe(job_id) for job_id in ("job-a", "job-b")}

    try:
        await asyncio.gather(
            run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
            run_pipeline("job-b", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        )
        said = [m for q in queues.values() for m in _download_messages(q)]
    finally:
        for job_id, queue in queues.items():
            event_bus.unsubscribe(job_id, queue)

    assert sum("Another job is already downloading" in m for m in said) == 1
    assert sum("while this one waited" in m for m in said) == 1
    assert sum(m == "Downloading video..." for m in said) == 1


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_two_jobs_about_different_videos_still_both_download(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-c", source_key=OTHER_KEY, source_url=OTHER_URL)
    downloader = CountingDownloader()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        run_pipeline("job-c", OTHER_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
    )

    assert sorted(downloader.calls) == sorted([YOUTUBE_URL, OTHER_URL])


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_video_we_cannot_name_is_fetched_by_whoever_wants_it(
    runs_db, tmp_path
):
    """Two jobs with no source key are two different videos as far as we know."""
    await _job(runs_db, "job-a", source_key=None)
    await _job(runs_db, "job-b", source_key=None)
    downloader = CountingDownloader()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        run_pipeline("job-b", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
    )

    assert len(downloader.calls) == 2


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_failed_download_releases_the_waiter_to_fetch_for_itself(
    runs_db, tmp_path
):
    """A run that comes away with nothing must not take everybody with it."""
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    downloader = CountingDownloader(fail_first=True)

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
        run_pipeline("job-b", YOUTUBE_URL, deps=_run_deps(tmp_path, runs_db, downloader)),
    )

    assert len(downloader.calls) == 2
    first, second = downloader.jobs
    assert (await _finished(runs_db, first)).status == "failed"
    rescued = await _finished(runs_db, second)
    assert rescued.status == "complete", f"pipeline failed: {rescued.error}"
    assert (tmp_path / "jobs" / second / "source.mp4").read_bytes() == b"video-bytes-2"


@pytest.mark.asyncio
async def test_every_leg_of_an_ab_test_launched_at_once_downloads_once(
    user_client, db, tmp_path
):
    """The endpoint's own three jobs, run the way the endpoint runs them.

    This one stays on the suite's database, because the jobs are minted by the
    route. It asserts only on what the downloader was asked for, which is not
    something either run wrote down.
    """
    res = await user_client.post("/api/projects", json={"name": "AB"})
    assert res.status_code in (200, 201), res.text
    project_id = res.json()["id"]

    prompt_version_ids = []
    for prompt in ("Funny bits", "Useful bits", "Sad bits"):
        res = await user_client.post(
            f"/api/projects/{project_id}/prompts", json={"system_prompt": prompt}
        )
        assert res.status_code in (200, 201), res.text
        prompt_version_ids.append(res.json()["id"])

    source = "https://www.youtube.com/watch?v=abraceovide"
    res = await user_client.post("/api/jobs/ab-test", json={
        "source": source,
        "prompt_version_ids": prompt_version_ids,
        "project_id": project_id,
    })
    assert res.status_code == 200, res.text
    job_ids = res.json()["job_ids"]
    assert len(job_ids) == 3

    from tests.conftest import TestSessionLocal

    downloader = CountingDownloader()
    deps = _run_deps(tmp_path, TestSessionLocal, downloader)
    await asyncio.gather(
        *(run_pipeline(job_id, source, deps=deps) for job_id in job_ids)
    )

    assert len(downloader.calls) == 1, (
        "an A/B test fetched the same video once per leg"
    )


# ---- taking a copy of somebody else's fetch ----

@pytest.mark.asyncio
async def test_a_copy_that_cannot_be_made_is_a_miss_and_leaves_nothing(tmp_path):
    """The other job was deleted between the hand-off and here."""
    gone = source_download.DownloadedSource(
        path=tmp_path / "jobs" / "job-a" / "source.mp4", title="T", size_bytes=1
    )
    destination = tmp_path / "jobs" / "job-b" / "source.mp4"
    destination.parent.mkdir(parents=True)

    assert await source_download.copy_for(gone, destination) is False
    assert not destination.exists(), (
        "a half-written source would be mistaken for a whole one by the next stage"
    )


@pytest.mark.asyncio
async def test_a_copy_is_the_waiters_own_file(tmp_path):
    fetched = tmp_path / "jobs" / "job-a" / "source.mp4"
    fetched.parent.mkdir(parents=True)
    fetched.write_bytes(b"video-bytes-1")
    destination = tmp_path / "jobs" / "job-b" / "source.mp4"
    destination.parent.mkdir(parents=True)

    shared = source_download.DownloadedSource(path=fetched, title="T", size_bytes=13)
    assert await source_download.copy_for(shared, destination) is True

    fetched.unlink()
    assert destination.read_bytes() == b"video-bytes-1"


@pytest.mark.asyncio
async def test_a_finished_download_leaves_nothing_behind():
    async with source_download.one_download(YOUTUBE_KEY) as production:
        assert production.is_producer
        production.produced(
            source_download.DownloadedSource(path=Path("x"), title=None, size_bytes=0)
        )
    assert source_download._downloads.pending == {}
