"""End-to-end pipeline test using fake services.

This is the "integration test that catches wiring bugs unit tests can't"
mentioned in the Stage-seam refactor. It assembles the real pipeline
(run_pipeline + all stages + ProgressReporter) against fake collaborators that
do not touch ffmpeg, Whisper, OpenAI, or remote storage. It proves the wiring:
that download → transcribe → analyze → process-clips runs in order, that the
job record reaches status="complete", that progress events flow, and that
clip + export records persist."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.config import settings
from app.db_models import Overlay, Project
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.models import ClipSuggestion, Transcript, TranscriptSegment, Word
from app.services.pipeline import (
    PipelineDeps,
    claim_pipeline,
    release_pipeline,
    request_cancel,
    run_pipeline,
)


# ---- fakes ----

class FakeDownloader:
    """Touches the output path to simulate a successful download."""

    def __init__(self):
        self.calls: list[tuple] = []

    def download_video(self, url: str, output_path: Path, job_id: str):
        self.calls.append((url, output_path, job_id))
        output_path.write_bytes(b"fake-video-bytes")
        return output_path, "Fake Title", len(b"fake-video-bytes")


class FakeTranscriber:
    """Returns a small transcript with two words covering a known range."""

    def __init__(self):
        self.calls: list[tuple] = []

    def transcribe(self, video_path: Path, job_dir: Path) -> Transcript:
        # Whisper cannot transcribe a file that is not there, so neither may
        # this. A stand-in that accepts a missing input lets a pipeline that
        # never produced one pass.
        assert Path(video_path).exists(), f"source video missing: {video_path}"
        self.calls.append((video_path, job_dir))
        words = [
            Word(start=0.0, end=1.0, text="Hello"),
            Word(start=1.0, end=2.0, text="world"),
        ]
        seg = TranscriptSegment(start=0.0, end=2.0, text="Hello world", words=words)
        return Transcript(duration=2.0, segments=[seg], language="en")


class FakeAnalyzer:
    """Returns two fixed clip suggestions for any transcript."""

    def __init__(self):
        self.analyze_transcript_calls: list[tuple] = []

    def analyze_transcript(self, transcript, system_prompt, min_dur, max_dur, user_prompt, *, model):
        self.analyze_transcript_calls.append(
            (transcript, system_prompt, min_dur, max_dur, user_prompt)
        )
        return [
            ClipSuggestion(
                start_time=0.0,
                end_time=1.0,
                title="First Clip",
                description="One",
                virality_score=8,
                reasoning="Snappy",
            ),
            ClipSuggestion(
                start_time=1.0,
                end_time=2.0,
                title="Second Clip",
                description="Two",
                virality_score=6,
                reasoning="Punchy",
            ),
        ]


class FakeFfmpegService:
    """Stands in for extractor / cropper / captioner / exporter.

    Each call records its arguments and touches the output path so subsequent
    pipeline stages see the file exists (`stat().st_size` is read by the
    export step)."""

    def __init__(self, name: str):
        self.name = name
        self.calls: list[tuple] = []
        self.preview_calls: list[tuple] = []

    def _require(self, path) -> None:
        # ffmpeg fails when its input is not there, so this fails too. A
        # stand-in that quietly invents an output for a missing input passes
        # code that the real tool would reject.
        assert Path(path).exists(), f"{self.name} input missing: {path}"

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.name.encode())
        return path

    def extract_clip(self, source, start, end, output):
        self._require(source)
        self.calls.append(("extract", source, start, end, output))
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        self._require(input_path)
        self.calls.append(("crop", input_path, output_path))
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self._require(video_path)
        self.calls.append(("caption", video_path, len(words), output_path))
        return self._touch(output_path)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self._require(input_path)
        self.calls.append(("export", input_path, platform, output_path, max_duration))
        return self._touch(output_path)

    def render_preview(self, input_path, output_path):
        # Kept out of `calls`, which counts exports: a preview is not one, and
        # folding it in would quietly change what the export-count assertions
        # in this file mean.
        self._require(input_path)
        self.preview_calls.append((input_path, output_path))
        # Carries its input's bytes through rather than stamping its own name.
        # A preview re-encodes one particular video, and which one is the whole
        # question the preview tests here ask - a stub that answered with its
        # own name would let a preview of the wrong stage's output pass.
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(Path(input_path).read_bytes())
        return output_path

    def mix_audio(self, video_path, audio_track_path, output_path, volume, fade_in, fade_out):
        self._require(video_path)
        self._require(audio_track_path)
        self.calls.append(("mix", video_path, audio_track_path, output_path, volume))
        return self._touch(output_path)

    def apply_overlays(
        self,
        video_path,
        output_path,
        intro_path=None,
        intro_media_type=None,
        intro_duration=2.0,
        outro_path=None,
        outro_media_type=None,
        outro_duration=3.0,
    ):
        self._require(video_path)
        self.calls.append(("overlay", video_path, output_path, intro_path, outro_path))
        return self._touch(output_path)


async def _run_in_thread(func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs):
    """Synchronous shim for run_in_thread: just call the function inline.

    Mirrors run_transcription_in_thread's contract: if a cancellation check is
    supplied it runs at the point the real GPU slot would have been acquired,
    before any work.
    """
    if check_cancelled is not None:
        check_cancelled()
    if on_started is not None:
        await on_started()
    return func(*args, **kwargs)


# ---- fixtures ----

@pytest_asyncio.fixture
async def pipeline_user(db):
    from app.db_models import User

    user = User(
        id="pipe-user",
        email="pipe@test.com",
        name="Pipe User",
        google_id="google-pipe",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


def _build_fake_deps(tmp_path: Path, session_maker) -> tuple[PipelineDeps, dict]:
    """Build a PipelineDeps wired to fakes plus a dict of the fakes for
    assertions."""
    from app.services.storage import get_storage_backend

    fakes = {
        "downloader": FakeDownloader(),
        "transcriber": FakeTranscriber(),
        "analyzer": FakeAnalyzer(),
        "extractor": FakeFfmpegService("extractor"),
        "cropper": FakeFfmpegService("cropper"),
        "captioner": FakeFfmpegService("captioner"),
        "exporter": FakeFfmpegService("exporter"),
        "audio_mixer": FakeFfmpegService("audio_mixer"),
        "overlay": FakeFfmpegService("overlay"),
    }
    deps = PipelineDeps(
        downloader=fakes["downloader"],
        transcriber=fakes["transcriber"],
        analyzer=fakes["analyzer"],
        extractor=fakes["extractor"],
        cropper=fakes["cropper"],
        captioner=fakes["captioner"],
        audio_mixer=fakes["audio_mixer"],
        overlay=fakes["overlay"],
        exporter=fakes["exporter"],
        merger=SimpleNamespace(),
        run_in_thread=_run_in_thread,
        run_transcription_in_thread=_run_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=session_maker,
        publish=event_bus.publish,
        data_dir=tmp_path,
    )
    return deps, fakes


def _drain(queue) -> list[dict]:
    """Pull every event currently queued without blocking."""
    items = []
    while not queue.empty():
        items.append(queue.get_nowait())
    return items


# ---- the test ----

@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_run_pipeline_runs_end_to_end_with_fake_services(
    db, pipeline_user, tmp_path
):
    """The assembled pipeline downloads, transcribes, analyzes, processes
    clips for each suggestion + platform, persists clip records, and finishes
    in status=complete."""
    from tests.conftest import TestSessionLocal

    job_id = "pipe-job-1"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram,tiktok",
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    queue = event_bus.subscribe(job_id)
    try:
        await run_pipeline(job_id, "https://example.com/v", deps=deps)
    finally:
        event_bus.unsubscribe(job_id, queue)

    loaded_early = await get_job(db, job_id)
    assert loaded_early.status == "complete", f"pipeline failed: {loaded_early.error}"

    # Each fake service was called at least once.
    assert len(fakes["downloader"].calls) == 1
    assert len(fakes["transcriber"].calls) == 1
    assert len(fakes["analyzer"].analyze_transcript_calls) == 1
    # Two suggestions × {extract, crop, caption} = 6 ffmpeg-ish per-segment calls
    assert len(fakes["extractor"].calls) == 2
    assert len(fakes["cropper"].calls) == 2
    assert len(fakes["captioner"].calls) == 2
    # Two suggestions × two platforms = 4 platform exports
    assert len(fakes["exporter"].calls) == 4

    # The job record reflects a successful run with both clips persisted.
    loaded = await get_job(db, job_id)
    assert loaded.status == "complete"
    assert loaded.progress_percent == 100
    assert loaded.finished_at is not None
    assert len(loaded.clips) == 2
    titles = sorted(c.title for c in loaded.clips)
    assert titles == ["First Clip", "Second Clip"]
    # Each clip has one export per requested platform.
    for clip in loaded.clips:
        exported_platforms = sorted(e.platform for e in clip.exports)
        assert exported_platforms == ["instagram", "tiktok"]

    # The event stream emitted a final "complete" with the clip count.
    events = _drain(queue)
    completes = [e for e in events if e["event"] == "complete"]
    assert len(completes) == 1
    assert completes[0]["data"] == {"total_clips": 2}
    # Progress events fired at least once (we don't pin the exact count — that
    # would couple the test to stage internals).
    assert any(e["event"] == "progress" for e in events)

    # The reported percentage never goes backwards. A renderer step missing
    # from the pipeline's percent map falls back to the clip's base percentage,
    # which reads as the bar snapping backwards for the length of that step —
    # the preview encode did exactly that when it arrived without an entry.
    percents = [
        e["data"]["percent"]
        for e in events
        if e["event"] == "progress" and "percent" in e["data"]
    ]
    assert percents == sorted(percents), (
        f"progress went backwards: {percents}"
    )


async def _seed_music_track(db, user) -> tuple[str, str]:
    """A project with one audio track, its file sitting where the renderer
    expects it. Returns the project id and the track id."""
    from app.db_models import AudioTrack, Project

    project = Project(id="proj-music", user_id=user.id, name="Music Project")
    track = AudioTrack(
        id="track-1",
        project_id=project.id,
        user_id=user.id,
        filename="bed.mp3",
        original_name="bed.mp3",
    )
    db.add(project)
    db.add(track)
    await db.commit()

    track_path = settings.data_dir / "projects" / project.id / "audio" / track.filename
    track_path.parent.mkdir(parents=True, exist_ok=True)
    track_path.write_bytes(b"music")
    return project.id, track.id


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_clip_with_background_music_previews_with_the_music(
    db, approved_user, user_client
):
    """The preview is the only thing most people look at, so it has to be the
    finished clip. A run that mixes in background music must leave the preview
    holding the mixed video: someone who adds a track and hears silence has no
    way to tell a working mix from a broken one."""
    from tests.conftest import TestSessionLocal

    _, track_id = await _seed_music_track(db, approved_user)

    job_id = "pipe-job-music"
    await create_job(
        db,
        job_id=job_id,
        user_id=approved_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
        audio_config=json.dumps({"audio_track_id": track_id, "volume": 0.2}),
    )
    await db.commit()

    deps, fakes = _build_fake_deps(settings.data_dir, TestSessionLocal)
    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"
    assert [c[0] for c in fakes["audio_mixer"].calls] == ["mix", "mix"]

    # Fetched the way the browser fetches it, from the URL the clip records.
    for clip in loaded.clips:
        response = await user_client.get(clip.preview_url)
        assert response.status_code == 200
        assert response.content == b"audio_mixer"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_clip_with_an_intro_previews_with_the_intro(
    db, approved_user, user_client
):
    """The same holds for the intro and outro, which are added after the music
    and replace the video again. The preview has to be what the export is."""
    from tests.conftest import TestSessionLocal

    project = Project(id="proj-intro", user_id=approved_user.id, name="Intro Project")
    intro = Overlay(
        id="overlay-1",
        project_id=project.id,
        user_id=approved_user.id,
        overlay_type="intro",
        media_type="image",
        filename="card.png",
        original_name="card.png",
        duration=2.0,
    )
    db.add(project)
    db.add(intro)
    await db.commit()

    intro_path = settings.data_dir / "projects" / project.id / "overlays" / intro.filename
    intro_path.parent.mkdir(parents=True, exist_ok=True)
    intro_path.write_bytes(b"card")

    job_id = "pipe-job-intro"
    await create_job(
        db,
        job_id=job_id,
        user_id=approved_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
        overlay_config=json.dumps({"intro_overlay_id": intro.id, "intro_duration": 2.0}),
    )
    await db.commit()

    deps, fakes = _build_fake_deps(settings.data_dir, TestSessionLocal)
    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"
    assert [c[0] for c in fakes["overlay"].calls] == ["overlay", "overlay"]

    for clip in loaded.clips:
        response = await user_client.get(clip.preview_url)
        assert response.status_code == 200
        assert response.content == b"overlay"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_compilation_is_stitched_from_clip_bodies_not_decorated_clips(
    db, approved_user, monkeypatch
):
    """A compilation stitches whole clips end to end, and each clip's intro card
    belongs to that clip rather than to the compilation. Handing the decorated
    clip to the merge would play the intro once per clip and bake each clip's
    background music into its own segment."""
    from app.routes.clips import _run_merge_pipeline
    from app.services import merger
    from tests.conftest import TestSessionLocal

    project = Project(id="proj-merge", user_id=approved_user.id, name="Merge Project")
    intro = Overlay(
        id="overlay-merge",
        project_id=project.id,
        user_id=approved_user.id,
        overlay_type="intro",
        media_type="image",
        filename="card.png",
        original_name="card.png",
        duration=2.0,
    )
    db.add(project)
    db.add(intro)
    await db.commit()

    intro_path = settings.data_dir / "projects" / project.id / "overlays" / intro.filename
    intro_path.parent.mkdir(parents=True, exist_ok=True)
    intro_path.write_bytes(b"card")

    job_id = "pipe-job-merge-source"
    await create_job(
        db,
        job_id=job_id,
        user_id=approved_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
        overlay_config=json.dumps({"intro_overlay_id": intro.id, "intro_duration": 2.0}),
    )
    await db.commit()

    deps, _ = _build_fake_deps(settings.data_dir, TestSessionLocal)
    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    source_job = await get_job(db, job_id)
    assert source_job.status == "complete", f"pipeline failed: {source_job.error}"

    # Stitch those clips into one compilation, capturing what the merge is fed.
    merged_inputs: list[Path] = []

    def _fake_merge(paths, output, transition="cut", fade_duration=0.5):
        merged_inputs.extend(Path(p) for p in paths)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"merged")
        return output

    monkeypatch.setattr(merger, "merge_clips", _fake_merge)
    monkeypatch.setattr(merger, "_get_duration", lambda path: 1.0)

    async def _no_exports(*args, **kwargs):
        return []

    monkeypatch.setattr("app.routes.clips.export_video", _no_exports)

    merge_job_id = "pipe-job-merge"
    await create_job(
        db,
        job_id=merge_job_id,
        user_id=approved_user.id,
        source_type="merge",
        platforms="instagram",
        mode="merge",
    )
    await db.commit()

    await _run_merge_pipeline(
        job_id=merge_job_id,
        clip_records=[
            (c.job_id, c.resolved_artifact_name, c.resolved_edit_base_filename)
            for c in sorted(source_job.clips, key=lambda c: c.index)
        ],
        transition="cut",
        fade_duration=0.5,
        platforms=["instagram"],
        session_maker=TestSessionLocal,
    )

    merge_job = await get_job(db, merge_job_id)
    assert merge_job.status == "complete", f"merge failed: {merge_job.error}"

    assert len(merged_inputs) == 2
    for path in merged_inputs:
        assert path.read_bytes() == b"captioner", (
            f"{path.name} carries the clip's intro into the compilation"
        )


@pytest.mark.asyncio
async def test_waiting_for_gpu_is_saved_before_transcribing(
    db, pipeline_user, tmp_path
):
    """A job queued behind the GPU records status waiting_for_gpu with the
    waiting message, then flips to transcribing once the GPU is its own.

    Both are saved, not just published: a user who reloads the page mid-wait
    has no live event stream, and the whole point of the state is that they can
    see they are waiting rather than working.
    """
    import dataclasses

    from tests.conftest import TestSessionLocal

    job_id = "pipe-gpu-wait"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    saved: list[tuple[str, int, str]] = []

    async def _snapshot() -> None:
        async with TestSessionLocal() as session:
            job = await get_job(session, job_id)
            saved.append(
                (job.status, job.progress_percent, job.progress_message)
            )

    async def queued_then_started(
        func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs
    ):
        """Stands in for a GPU that is busy when this job asks for it."""
        await on_queued()
        await _snapshot()
        if check_cancelled is not None:
            check_cancelled()
        await on_started()
        await _snapshot()
        return func(*args, **kwargs)

    deps = dataclasses.replace(deps, run_transcription_in_thread=queued_then_started)

    queue = event_bus.subscribe(job_id)
    try:
        await run_pipeline(job_id, "https://example.com/v", deps=deps)
    finally:
        event_bus.unsubscribe(job_id, queue)

    waiting, transcribing = saved
    assert waiting[0] == "waiting_for_gpu"
    assert "waiting for the gpu" in waiting[2].lower()
    assert transcribing[0] == "transcribing"
    assert "transcribing audio" in transcribing[2].lower()
    # Percentages stay monotonic across the pair.
    assert waiting[1] <= transcribing[1]

    # Both moments also reached the live event stream, in order.
    messages = [
        e["data"]["message"]
        for e in _drain(queue)
        if e["event"] == "progress" and e["data"].get("step") == "transcribe"
    ]
    assert messages[0] == waiting[2]
    assert messages[1] == transcribing[2]

    assert len(fakes["transcriber"].calls) == 1
    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_run_pipeline_cancels_between_clips(db, pipeline_user, tmp_path):
    """Requesting cancellation while clip N is processing halts the loop
    before clip N+1 starts. The completed clip stays persisted; remaining
    clips never reach the extractor."""
    from tests.conftest import TestSessionLocal

    job_id = "pipe-cancel-1"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram,tiktok",
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    # Request cancellation after the first clip's two platform exports finish.
    # The next iteration of the per-clip loop must observe it before running.
    original_export = fakes["exporter"].export_for_platform

    def export_then_maybe_cancel(input_path, platform, output_path, max_duration=None):
        result = original_export(input_path, platform, output_path, max_duration)
        if len(fakes["exporter"].calls) == 2:
            request_cancel(job_id)
        return result

    fakes["exporter"].export_for_platform = export_then_maybe_cancel

    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    loaded = await get_job(db, job_id)
    assert loaded.status == "cancelled"
    assert loaded.error == "Cancelled by user"
    # Only the first clip persisted; the second never started.
    assert len(loaded.clips) == 1
    assert len(fakes["extractor"].calls) == 1


@pytest.mark.asyncio
async def test_a_new_run_does_not_inherit_an_older_runs_cancel(
    db, pipeline_user, tmp_path,
):
    """Cancellation is checked between stages and never after the last one, so
    a job cancelled during its final stage keeps the flag for the life of the
    process. The next run must not stop at its first check having done nothing
    - to the user that is a retry that silently did not happen."""
    from tests.conftest import TestSessionLocal

    job_id = "pipe-stale-cancel"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)

    request_cancel(job_id)
    assert claim_pipeline(job_id)
    try:
        await run_pipeline(job_id, "https://example.com/v", deps=deps)
    finally:
        release_pipeline(job_id)

    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"
    assert len(fakes["downloader"].calls) == 1
    assert len(fakes["transcriber"].calls) == 1


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_job_with_no_source_key_runs_the_whole_pipeline(
    db, pipeline_user, tmp_path
):
    """Jobs made before source keys existed have none, and no stage may care.
    "We do not know which video this is" is never a reason to behave
    differently: the run is the ordinary run, and the key is still absent at
    the end because nothing invented one."""
    from tests.conftest import TestSessionLocal

    job_id = "pipe-no-source-key"
    await create_job(
        db,
        job_id=job_id,
        user_id=pipeline_user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
        source_key=None,
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)
    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"
    assert loaded.source_key is None
    assert len(loaded.clips) == 2
    assert len(fakes["transcriber"].calls) == 1
