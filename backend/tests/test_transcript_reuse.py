"""A transcript is produced once per video, not once per job.

These drive the real pipeline against fakes. The transcriber fake counts its
calls and refuses a missing input the way Whisper would, so "this run did not
transcribe" is a fact about the run rather than an absence of evidence. No real
model is ever constructed.

The tests that drive the pipeline and nothing else carry ``real_pipeline``, the
marker for a test that wants a real run and stubs the stages itself.

The three at the bottom, which mint their second job through the API, must not:
the marker also un-stubs the launch the *route* makes, and that one would reach
for the real downloader and the real Whisper. They create the job with the route
and then drive the pipeline themselves with fakes.
"""

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db_models import Project, Tenant, TranscriptRecord, User
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.models import ClipSuggestion, Transcript, TranscriptSegment, Word
from app.services.pipeline import PipelineDeps, request_cancel, run_pipeline
from app.services.storage import get_storage_backend
from tests.conftest import TestSessionLocal

YOUTUBE_URL = "https://www.youtube.com/watch?v=sharedvideo"
YOUTUBE_KEY = "youtube:sharedvideo"
UPLOAD_KEY = "sha256:" + "ab" * 32


# ---- fakes ----

class FakeDownloader:
    def download_video(self, url: str, output_path: Path, job_id: str):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"fake-video-bytes")
        return output_path, "Fake Title", len(b"fake-video-bytes")


class CountingTranscriber:
    """Counts transcriptions and, like Whisper, refuses a missing input."""

    def __init__(self, text: str = "Hello world"):
        self.calls: list[tuple] = []
        self.text = text

    def transcribe(self, video_path: Path, job_dir: Path) -> Transcript:
        assert Path(video_path).exists(), f"source video missing: {video_path}"
        self.calls.append((video_path, job_dir))
        words = [
            Word(start=0.0, end=1.0, text=self.text.split()[0]),
            Word(start=1.0, end=2.0, text=self.text.split()[-1]),
        ]
        seg = TranscriptSegment(start=0.0, end=2.0, text=self.text, words=words)
        return Transcript(duration=2.0, segments=[seg], language="en")


class FakeAnalyzer:
    def analyze_transcript(self, transcript, system_prompt, min_dur, max_dur, user_prompt, *, model):
        return [
            ClipSuggestion(
                start_time=0.0, end_time=1.0, title="First Clip",
                description="One", virality_score=8, reasoning="Snappy",
            ),
        ]


class ExplodingAnalyzer:
    def analyze_transcript(self, *args, **kwargs):
        raise RuntimeError("the analyzer fell over")


class FakeFfmpegService:
    def __init__(self, name: str):
        self.name = name

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.name.encode())
        return path

    def _require(self, path) -> None:
        assert Path(path).exists(), f"{self.name} input missing: {path}"

    def extract_clip(self, source, start, end, output):
        self._require(source)
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        self._require(input_path)
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self._require(video_path)
        return self._touch(output_path)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self._require(input_path)
        return self._touch(output_path)

    def render_preview(self, input_path, output_path):
        self._require(input_path)
        return self._touch(output_path)


async def _run_in_thread(func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs):
    if check_cancelled is not None:
        check_cancelled()
    if on_started is not None:
        await on_started()
    return func(*args, **kwargs)


def _deps(tmp_path: Path, transcriber=None, **overrides) -> PipelineDeps:
    deps = PipelineDeps(
        downloader=FakeDownloader(),
        transcriber=transcriber or CountingTranscriber(),
        analyzer=FakeAnalyzer(),
        extractor=FakeFfmpegService("extractor"),
        cropper=FakeFfmpegService("cropper"),
        captioner=FakeFfmpegService("captioner"),
        audio_mixer=SimpleNamespace(),
        overlay=SimpleNamespace(),
        exporter=FakeFfmpegService("exporter"),
        merger=SimpleNamespace(),
        run_in_thread=_run_in_thread,
        run_transcription_in_thread=_run_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=TestSessionLocal,
        publish=event_bus.publish,
        data_dir=tmp_path,
        whisper_model_size="large-v3-turbo",
        transcription_runtime=lambda: ("cuda", "int8"),
    )
    return dataclasses.replace(deps, **overrides) if overrides else deps


# ---- world ----

@pytest_asyncio.fixture
async def world(db):
    """Two people in two different tenants, each with a personal project too."""
    db.add_all([
        User(id="alice", email="a@t.com", name="A", google_id="g-a", role="approved"),
        User(id="bob", email="b@t.com", name="B", google_id="g-b", role="approved"),
        Tenant(id="t1", name="One"),
        Tenant(id="t2", name="Two"),
    ])
    await db.flush()
    db.add_all([
        Project(id="p_t1", user_id="alice", name="T1", tenant_id="t1"),
        Project(id="p_t2", user_id="bob", name="T2", tenant_id="t2"),
        Project(id="p_solo", user_id="alice", name="Solo", tenant_id=None),
    ])
    await db.commit()
    return db


async def _job(db, job_id, *, source_key, project_id="p_t1", user_id="alice",
               source_type="youtube", source_url=YOUTUBE_URL):
    await create_job(
        db,
        job_id=job_id,
        user_id=user_id,
        project_id=project_id,
        source_type=source_type,
        source_url=source_url if source_type == "youtube" else None,
        source_key=source_key,
        platforms="instagram",
    )
    await db.commit()


def _upload_source(tmp_path: Path, job_id: str) -> str:
    """An upload has no URL, so its bytes are already in the job directory."""
    path = tmp_path / "jobs" / job_id / "source.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake-uploaded-bytes")
    return str(path)


async def _entries(db) -> list[TranscriptRecord]:
    result = await db.execute(select(TranscriptRecord))
    return list(result.scalars().all())


async def _assert_completed(db, job_id):
    job = await get_job(db, job_id)
    assert job.status == "complete", f"pipeline failed: {job.error}"


def _transcribe_messages(queue) -> list[str]:
    messages = []
    while not queue.empty():
        event = queue.get_nowait()
        if event["event"] == "progress" and event["data"].get("step") == "transcribe":
            messages.append(event["data"]["message"])
    return messages


# ---- reuse across jobs ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_same_youtube_video_is_only_transcribed_once(world, tmp_path):
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)

    first = CountingTranscriber()
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path, first))
    second = CountingTranscriber()
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, second))

    assert len(first.calls) == 1
    assert second.calls == []
    await _assert_completed(world, "job-a")
    await _assert_completed(world, "job-b")


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_reused_transcript_becomes_the_second_jobs_own(world, tmp_path):
    """Everything downstream - the transcript endpoint, translation, a later
    run of the same job - reads the job's own file, so a reused transcript has
    to be indistinguishable from a fresh one to all of them."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path))

    own = json.loads((tmp_path / "jobs" / "job-b" / "transcript.json").read_text())
    assert own["segments"][0]["text"] == "Hello world"
    assert own["segments"][0]["words"], "word timings have to survive the round trip"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_changing_the_whisper_model_transcribes_again(world, tmp_path):
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    upgraded = CountingTranscriber()
    await run_pipeline(
        "job-b", YOUTUBE_URL,
        deps=_deps(tmp_path, upgraded, whisper_model_size="large-v4"),
    )

    assert len(upgraded.calls) == 1
    entries = await _entries(world)
    assert sorted(e.model_size for e in entries) == ["large-v3-turbo", "large-v4"]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_job_whose_video_we_cannot_name_files_nothing(world, tmp_path):
    await _job(world, "job-a", source_key=None)
    await _job(world, "job-b", source_key=None)

    first = CountingTranscriber()
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path, first))
    second = CountingTranscriber()
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, second))

    assert await _entries(world) == []
    assert len(first.calls) == 1
    assert len(second.calls) == 1
    await _assert_completed(world, "job-b")


# ---- who may reuse what ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_youtube_transcript_crosses_tenants(world, tmp_path):
    await _job(world, "job-a", source_key=YOUTUBE_KEY, project_id="p_t1", user_id="alice")
    await _job(world, "job-b", source_key=YOUTUBE_KEY, project_id="p_t2", user_id="bob")

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))
    elsewhere = CountingTranscriber()
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, elsewhere))

    assert elsewhere.calls == []
    entry, = await _entries(world)
    assert entry.scope == "global"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_an_upload_transcript_does_not_cross_tenants(world, tmp_path):
    """A hit needs byte-identical files, so the requester already holds the
    content. All a shared entry could tell them is that somebody else had it
    first - a leak for no benefit worth having."""
    await _job(world, "job-a", source_key=UPLOAD_KEY, project_id="p_t1",
               user_id="alice", source_type="upload")
    await _job(world, "job-b", source_key=UPLOAD_KEY, project_id="p_t2",
               user_id="bob", source_type="upload")

    await run_pipeline("job-a", _upload_source(tmp_path, "job-a"), deps=_deps(tmp_path))
    other_tenant = CountingTranscriber()
    await run_pipeline(
        "job-b", _upload_source(tmp_path, "job-b"),
        deps=_deps(tmp_path, other_tenant),
    )

    assert len(other_tenant.calls) == 1
    assert sorted(e.scope for e in await _entries(world)) == ["tenant:t1", "tenant:t2"]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_an_upload_transcript_is_reused_inside_one_tenant(world, tmp_path):
    await _job(world, "job-a", source_key=UPLOAD_KEY, project_id="p_t1",
               user_id="alice", source_type="upload")
    await _job(world, "job-b", source_key=UPLOAD_KEY, project_id="p_t1",
               user_id="bob", source_type="upload")

    await run_pipeline("job-a", _upload_source(tmp_path, "job-a"), deps=_deps(tmp_path))
    same_tenant = CountingTranscriber()
    await run_pipeline(
        "job-b", _upload_source(tmp_path, "job-b"),
        deps=_deps(tmp_path, same_tenant),
    )

    assert same_tenant.calls == []
    entry, = await _entries(world)
    assert entry.scope == "tenant:t1"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_personal_upload_transcript_is_filed_under_its_owner(world, tmp_path):
    await _job(world, "job-a", source_key=UPLOAD_KEY, project_id="p_solo",
               user_id="alice", source_type="upload")

    await run_pipeline("job-a", _upload_source(tmp_path, "job-a"), deps=_deps(tmp_path))

    entry, = await _entries(world)
    assert entry.scope == "user:alice"


# ---- the shared entry holds raw Whisper output, always ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_hand_edited_transcript_is_used_by_its_job_and_never_shared(
    world, tmp_path
):
    """Corrections belong to the job that was edited, not to the video. Sharing
    them would quietly rewrite what every other job about that video sees."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))

    edited_path = tmp_path / "jobs" / "job-a" / "transcript.json"
    edited = json.loads(edited_path.read_text())
    edited["segments"][0]["text"] = "Hello, world!"
    edited["segments"].append(
        {"start": 2.0, "end": 3.0, "text": "A line the model missed", "words": []}
    )
    edited_path.write_text(json.dumps(edited))

    rerun = CountingTranscriber()
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path, rerun))

    assert rerun.calls == [], "the job's own transcript comes first"
    entry, = await _entries(world)
    assert entry.segment_count == 1, "the edit must not have been written back"
    stored = json.loads((tmp_path / entry.storage_key).read_text())
    assert stored["segments"][0]["text"] == "Hello world"


# ---- the entry is filed the moment transcription succeeds ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_the_entry_survives_a_later_stage_failing(world, tmp_path):
    """The transcript is valid whether or not what came after it worked, and a
    run that broke afterwards is exactly when the expensive part is worth
    keeping."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)

    await run_pipeline(
        "job-a", YOUTUBE_URL, deps=_deps(tmp_path, analyzer=ExplodingAnalyzer()),
    )

    job = await get_job(world, "job-a")
    assert job.status == "failed"
    entry, = await _entries(world)
    assert entry.segment_count == 1


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_cancelling_after_transcription_keeps_the_expensive_part(world, tmp_path):
    """Cancellation is checked between stages, so a cancel asked for during
    transcription stops the run once transcription has finished. That is the
    moment the work is most worth keeping: whoever cancelled will very likely
    start the video again."""
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)

    class CancellingTranscriber(CountingTranscriber):
        def transcribe(self, video_path, job_dir):
            result = super().transcribe(video_path, job_dir)
            request_cancel("job-a")
            return result

    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path, CancellingTranscriber()))

    cancelled = await get_job(world, "job-a")
    assert cancelled.status == "cancelled"
    entry, = await _entries(world)
    assert entry.segment_count == 1

    # And the next job about that video pays nothing for the cancelled run.
    after = CountingTranscriber()
    await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, after))
    assert after.calls == []
    await _assert_completed(world, "job-b")


# ---- degradation ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_stored_transcript_that_has_gone_missing_is_transcribed_again(
    world, tmp_path, caplog
):
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)
    await run_pipeline("job-a", YOUTUBE_URL, deps=_deps(tmp_path))

    entry, = await _entries(world)
    (tmp_path / entry.storage_key).unlink()

    after_loss = CountingTranscriber()
    with caplog.at_level("WARNING"):
        await run_pipeline("job-b", YOUTUBE_URL, deps=_deps(tmp_path, after_loss))

    assert len(after_loss.calls) == 1
    await _assert_completed(world, "job-b")
    assert any("missing or unreadable" in r.getMessage() for r in caplog.records)
    # The false claim was replaced rather than left to trip up the next job.
    replacement, = await _entries(world)
    assert (tmp_path / replacement.storage_key).exists()


# ---- what the job page is told ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_progress_says_which_of_the_three_things_happened(world, tmp_path):
    await _job(world, "job-a", source_key=YOUTUBE_KEY)
    await _job(world, "job-b", source_key=YOUTUBE_KEY)

    async def _messages(job_id):
        queue = event_bus.subscribe(job_id)
        try:
            await run_pipeline(job_id, YOUTUBE_URL, deps=_deps(tmp_path))
            return _transcribe_messages(queue)
        finally:
            event_bus.unsubscribe(job_id, queue)

    fresh = await _messages("job-a")
    own = await _messages("job-a")
    shared = await _messages("job-b")

    assert fresh[-1] == "Transcription complete (1 segments)"
    assert own[-1] == (
        "Using this job's existing transcript (skipped transcription) - 1 segments"
    )
    assert shared[-1] == (
        "Reusing this video's transcript from an earlier job "
        "(skipped transcription) - 1 segments"
    )


# ---- every path that mints a second job about one video ----

async def _seed_stored_transcript(tmp_path, source_key, user_id="user-1", tenant_id=None):
    from app.services import transcript_cache
    from app.services.storage import LocalStorageBackend

    identity = transcript_cache.identity_for(
        source_key, model_size="large-v3-turbo", user_id=user_id, tenant_id=tenant_id
    )
    # A key this cannot scope seeds nothing, and store() swallows the failure -
    # so without this the test fails much later on "the transcriber was called",
    # which says nothing about why. An eleven-character video id is easy to get
    # wrong; fail here, where the message names the cause.
    assert identity is not None, f"cannot scope a transcript for {source_key!r}"
    words = [Word(start=0.0, end=1.0, text="Hello"), Word(start=1.0, end=2.0, text="world")]
    transcript = Transcript(
        duration=2.0, language="en",
        segments=[TranscriptSegment(start=0.0, end=2.0, text="Hello world", words=words)],
    )
    await transcript_cache.store(
        transcript, identity,
        session_maker=TestSessionLocal, storage=LocalStorageBackend(),
        data_dir=tmp_path, device="cuda", compute_type="int8",
    )


async def _project_via_api(client, name) -> str:
    res = await client.post("/api/projects", json={"name": name})
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


@pytest.mark.asyncio
async def test_a_batch_reuses_a_stored_transcript(user_client, db, tmp_path):
    await _seed_stored_transcript(tmp_path, "youtube:batchvideoo")
    project_id = await _project_via_api(user_client, "Batch")

    res = await user_client.post("/api/jobs/batch", json={
        "project_id": project_id,
        "urls": ["https://www.youtube.com/watch?v=batchvideoo"],
    })
    assert res.status_code == 200, res.text
    job_id, = res.json()["job_ids"]

    transcriber = CountingTranscriber()
    await run_pipeline(
        job_id, "https://www.youtube.com/watch?v=batchvideoo",
        deps=_deps(tmp_path, transcriber),
    )

    assert transcriber.calls == []
    await _assert_completed(db, job_id)


@pytest.mark.asyncio
async def test_both_legs_of_an_ab_test_reuse_a_stored_transcript(
    user_client, db, tmp_path
):
    await _seed_stored_transcript(tmp_path, "youtube:abtestvideo")
    project_id = await _project_via_api(user_client, "AB")
    prompt_version_ids = []
    for prompt in ("Find the funny bits", "Find the useful bits"):
        res = await user_client.post(
            f"/api/projects/{project_id}/prompts", json={"system_prompt": prompt}
        )
        assert res.status_code in (200, 201), res.text
        prompt_version_ids.append(res.json()["id"])

    source = "https://www.youtube.com/watch?v=abtestvideo&t=90"
    res = await user_client.post("/api/jobs/ab-test", json={
        "source": source,
        "prompt_version_ids": prompt_version_ids,
        "project_id": project_id,
    })
    assert res.status_code == 200, res.text

    transcriber = CountingTranscriber()
    for job_id in res.json()["job_ids"]:
        await run_pipeline(job_id, source, deps=_deps(tmp_path, transcriber))

    assert transcriber.calls == []


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_reuses_a_stored_transcript(
    user_client, db, tmp_path
):
    from app.config import settings
    from app.db_models import JobRecord

    await _seed_stored_transcript(tmp_path, "youtube:retryvideoo")
    project = Project(id="p-retry", user_id="user-1", name="Retry")
    db.add(project)
    await db.flush()
    db.add(JobRecord(
        id="original", user_id="user-1", project_id="p-retry", status="complete",
        source_type="youtube", title="Original",
        source_url="https://www.youtube.com/watch?v=retryvideoo",
        source_key="youtube:retryvideoo",
    ))
    await db.commit()
    (settings.data_dir / "jobs" / "original" / "clips").mkdir(parents=True, exist_ok=True)

    res = await user_client.post(
        "/api/jobs/original/retry-with-prompt",
        json={"system_prompt": "Find the best bits"},
    )
    assert res.status_code == 200, res.text
    new_job_id = res.json()["job_id"]

    transcriber = CountingTranscriber()
    await run_pipeline(
        new_job_id, "https://www.youtube.com/watch?v=retryvideoo",
        deps=_deps(tmp_path, transcriber),
    )

    assert transcriber.calls == []
    await _assert_completed(db, new_job_id)
