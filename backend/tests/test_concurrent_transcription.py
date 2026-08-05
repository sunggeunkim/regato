"""One video, several jobs, all started at once: transcribed once.

The stored-transcript cache in test_transcript_reuse.py only helps a job that
starts after somebody else's transcript exists. A batch and an A/B test start
every one of their jobs in the same instant: they all look, they all miss, and
before this they all queued for the one GPU to transcribe identical audio in
turn. This module is about that case.

The pipeline tests here drive the *real* GPU seam
(``worker.run_transcription_in_thread``) rather than an inline stub, because
"the second job did not queue behind the first" is a claim about that seam and
a stub that runs everything inline cannot make it. The transcriber is still a
fake - it sleeps where Whisper would work, and counts.

They also run against their own database file rather than the suite's shared
in-memory one. See conftest's ``runs_db``: two runs at once need two
connections, and the suite's default gives every session the same one, so one
run's close rolls back what the other had committed and the job comes back at
whatever status the lost write was replacing.
"""

import asyncio
from pathlib import Path

import pytest

from app import worker
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.services import transcript_cache
from app.services.pipeline import run_pipeline
from app.models import Transcript, TranscriptSegment, Word
from tests.test_transcript_reuse import (
    YOUTUBE_KEY,
    YOUTUBE_URL,
    CountingTranscriber,
    _deps,
    _entries,
    _transcribe_messages,
)

OTHER_URL = "https://www.youtube.com/watch?v=othervideoo"
OTHER_KEY = "youtube:othervideoo"
UPLOAD_KEY = "sha256:" + "cd" * 32


class SlowTranscriber(CountingTranscriber):
    """Whisper's shape, with the minutes replaced by a fraction of a second.

    The sleep is the point: it is what makes "the second job arrived while the
    first was still transcribing" the case under test rather than a race.
    """

    def __init__(self, seconds: float = 0.2, text: str = "Hello world"):
        super().__init__(text)
        self.seconds = seconds

    def transcribe(self, video_path: Path, job_dir: Path) -> Transcript:
        import time

        time.sleep(self.seconds)
        return super().transcribe(video_path, job_dir)


def _real_gpu_deps(tmp_path, maker, transcriber):
    """Deps that claim the GPU the way production does."""
    return _deps(
        tmp_path,
        transcriber,
        run_transcription_in_thread=worker.run_transcription_in_thread,
        session_maker=maker,
    )


async def _job(maker, job_id, *, source_key=YOUTUBE_KEY, source_url=YOUTUBE_URL, **columns):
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
            **columns,
        )
        await db.commit()


async def _finished(maker, job_id):
    async with maker() as db:
        job = await get_job(db, job_id)
        assert job.status == "complete", f"pipeline failed: {job.error}"
        return job


def _transcript(text: str = "Hello world") -> Transcript:
    words = [Word(start=0.0, end=1.0, text="Hello"), Word(start=1.0, end=2.0, text="world")]
    return Transcript(
        duration=2.0,
        language="en",
        segments=[TranscriptSegment(start=0.0, end=2.0, text=text, words=words)],
    )


def _identity(source_key=YOUTUBE_KEY, *, user_id="alice", tenant_id=None):
    identity = transcript_cache.identity_for(
        source_key, model_size="large-v3-turbo", user_id=user_id, tenant_id=tenant_id
    )
    assert identity is not None
    return identity


# ---- the registry itself ----

@pytest.mark.asyncio
async def test_the_first_run_of_a_video_is_told_to_produce_it():
    async with transcript_cache.one_transcription(_identity()) as production:
        assert production.ready is None
        assert production.is_producer


@pytest.mark.asyncio
async def test_a_second_run_waits_for_the_first_rather_than_producing_its_own():
    produced = _transcript()
    waited = []
    started = asyncio.Event()
    release = asyncio.Event()

    async def leader():
        async with transcript_cache.one_transcription(_identity()) as production:
            assert production.ready is None
            started.set()
            await release.wait()
            production.produced(produced)

    async def follower():
        async def on_wait():
            waited.append(True)

        await started.wait()
        async with transcript_cache.one_transcription(
            _identity(), on_wait=on_wait
        ) as production:
            assert not production.is_producer
            return production.ready

    leading = asyncio.create_task(leader())
    following = asyncio.create_task(follower())
    await started.wait()
    await asyncio.sleep(0)
    release.set()

    got = await following
    await leading

    assert got is produced
    assert waited == [True], "the waiter was never told it was waiting"


@pytest.mark.asyncio
async def test_a_run_that_produces_nothing_releases_its_waiter_to_transcribe():
    """A leader that fails or is cancelled must not take everybody with it."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def leader():
        async with transcript_cache.one_transcription(_identity()):
            started.set()
            await release.wait()
            # Leaves without calling produced(), as a failed run would.

    async def follower():
        await started.wait()
        async with transcript_cache.one_transcription(_identity()) as production:
            return production.ready, production.is_producer

    leading = asyncio.create_task(leader())
    following = asyncio.create_task(follower())
    await started.wait()
    await asyncio.sleep(0)
    release.set()

    ready, is_producer = await following
    await leading

    assert ready is None
    assert is_producer, "the waiter should now be the one producing"


@pytest.mark.asyncio
async def test_a_finished_production_leaves_nothing_behind():
    async with transcript_cache.one_transcription(_identity()) as production:
        production.produced(_transcript())
    assert transcript_cache._flights.pending == {}

    async with transcript_cache.one_transcription(_identity()):
        pass
    assert transcript_cache._flights.pending == {}


@pytest.mark.asyncio
async def test_a_video_we_cannot_name_neither_joins_nor_blocks():
    """Two jobs with no identity are two different videos as far as we know."""
    async with transcript_cache.one_transcription(None) as first:
        async with transcript_cache.one_transcription(None) as second:
            assert first.ready is None and second.ready is None
            assert not first.is_producer and not second.is_producer
    assert transcript_cache._flights.pending == {}


@pytest.mark.asyncio
async def test_two_tenants_uploading_the_same_file_do_not_share_a_production():
    """The same bytes filed under two audiences are two productions.

    An upload is scoped to its tenant, so one tenant waiting on the other's
    transcription would hand it a transcript it may not read.
    """
    one = _identity(UPLOAD_KEY, user_id="alice", tenant_id="t1")
    two = _identity(UPLOAD_KEY, user_id="bob", tenant_id="t2")
    assert one.scope != two.scope

    async with transcript_cache.one_transcription(one) as first:
        async with transcript_cache.one_transcription(two) as second:
            assert first.is_producer and second.is_producer


@pytest.mark.asyncio
async def test_a_production_left_by_a_closed_loop_is_ignored_rather_than_waited_on():
    """A future belongs to its loop; awaiting one from another never returns.

    Production has a single loop and cannot reach this, but a test suite has one
    per test - and the failure would be a hang, which is the worst way for a
    cache to break.
    """
    stale_loop = asyncio.new_event_loop()
    try:
        transcript_cache._flights.pending[
            _flight_key_of(_identity())
        ] = stale_loop.create_future()
        async with transcript_cache.one_transcription(_identity()) as production:
            assert production.is_producer
    finally:
        transcript_cache._flights.pending.clear()
        stale_loop.close()


def _flight_key_of(identity):
    return transcript_cache._flight_key(identity)


@pytest.mark.asyncio
async def test_a_waiter_that_is_cancelled_does_not_cancel_the_production():
    produced = _transcript()
    started = asyncio.Event()
    release = asyncio.Event()

    async def leader():
        async with transcript_cache.one_transcription(_identity()) as production:
            started.set()
            await release.wait()
            production.produced(produced)

    async def waiter():
        async with transcript_cache.one_transcription(_identity()) as production:
            return production.ready

    leading = asyncio.create_task(leader())
    await started.wait()
    doomed = asyncio.create_task(waiter())
    patient = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    doomed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await doomed

    release.set()
    assert await patient is produced
    await leading


# ---- the pipeline, against the real GPU seam ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_two_jobs_about_one_video_started_together_transcribe_once(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    transcriber = SlowTranscriber()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
        run_pipeline("job-b", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
    )

    assert len(transcriber.calls) == 1, "the same audio was transcribed twice"
    await _finished(runs_db, "job-a")
    await _finished(runs_db, "job-b")
    # Both jobs own a copy: everything downstream reads the job's own file.
    for job_id in ("job-a", "job-b"):
        assert (tmp_path / "jobs" / job_id / "transcript.json").exists()
    async with runs_db() as db:
        assert len(await _entries(db)) == 1


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_waiting_job_says_so_and_never_queues_for_the_gpu(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-b")
    transcriber = SlowTranscriber()
    queues = {job_id: event_bus.subscribe(job_id) for job_id in ("job-a", "job-b")}

    try:
        await asyncio.gather(
            run_pipeline("job-a", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
            run_pipeline("job-b", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
        )
        messages = {job_id: _transcribe_messages(q) for job_id, q in queues.items()}
    finally:
        for job_id, queue in queues.items():
            event_bus.unsubscribe(job_id, queue)

    said = [m for said in messages.values() for m in said]
    assert sum("Another job is already transcribing" in m for m in said) == 1
    assert sum("while this one waited" in m for m in said) == 1
    assert not [m for m in said if "Waiting for the GPU" in m], (
        "a job waiting on another job's transcript should not also hold a place "
        "in the GPU queue, where unrelated jobs would be stuck behind it"
    )


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_two_jobs_about_different_videos_still_both_transcribe(
    runs_db, tmp_path
):
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-c", source_key=OTHER_KEY, source_url=OTHER_URL)
    transcriber = SlowTranscriber()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
        run_pipeline("job-c", OTHER_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
    )

    assert len(transcriber.calls) == 2
    async with runs_db() as db:
        assert len(await _entries(db)) == 2


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_forced_run_transcribes_even_beside_a_run_of_the_same_video(
    runs_db, tmp_path
):
    """Being asked to ignore every transcript already about means every one."""
    await _job(runs_db, "job-a")
    await _job(runs_db, "job-forced", force_transcribe=True)
    transcriber = SlowTranscriber()

    await asyncio.gather(
        run_pipeline("job-a", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)),
        run_pipeline(
            "job-forced", YOUTUBE_URL, deps=_real_gpu_deps(tmp_path, runs_db, transcriber)
        ),
    )

    assert len(transcriber.calls) == 2


@pytest.mark.asyncio
async def test_every_leg_of_an_ab_test_launched_at_once_transcribes_once(
    user_client, db, tmp_path
):
    """The endpoint's own three jobs, run the way the endpoint runs them.

    This one stays on the suite's database, because the jobs are minted by the
    route. It asserts only on what the transcriber was asked for, which is not
    something any of the three runs wrote down - the one stored entry is pinned
    by the two-job test above, on a database that can hold two runs at once.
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

    transcriber = SlowTranscriber()
    deps = _real_gpu_deps(tmp_path, TestSessionLocal, transcriber)
    await asyncio.gather(
        *(run_pipeline(job_id, source, deps=deps) for job_id in job_ids)
    )

    assert len(transcriber.calls) == 1, (
        "an A/B test transcribed the same video once per leg"
    )
