"""Video-to-clips pipeline.

The orchestrator is a fold over Stage objects. Each Stage carries the dual
emit-to-event-bus + save-to-job-record pattern via a ProgressReporter. Story
mode and standard mode share a single per-clip code path by treating both as
``ClipSource`` instances (1 segment vs N segments).

External surface (do not change without updating callers in routes/jobs.py):

- ``run_pipeline(job_id, source)``
- ``request_cancel(job_id)``
- ``is_cancel_pending(job_id)``
- ``claim_pipeline(job_id)``
- ``release_pipeline(job_id)``
- ``is_pipeline_running(job_id)``
- ``running_pipeline(job_id)``
- ``JobCancelledError``
"""

import json
from contextlib import contextmanager
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from app.models import ClipSuggestion, StorySuggestion, Transcript
from app.services import ffmpeg_utils, json_io
from app.worker import run_remote_in_thread as _run_remote_in_thread
from app.services.pipeline_runner import (
    JobCancelledError,
    ProgressReporter,
    Stage,
    run_stages,
)

__all__ = [
    "JobCancelledError",
    "PipelineContext",
    "PipelineDeps",
    "ClipSource",
    "request_cancel",
    "is_cancel_pending",
    "run_pipeline",
    "claim_pipeline",
    "release_pipeline",
    "is_pipeline_running",
    "running_pipeline",
    "default_deps",
]


# ---------- cancellation registry (preserved external surface) ----------

_cancelled_jobs: set[str] = set()

# Jobs with a pipeline actually running right now.
#
# A job's status cannot answer this. A run stranded by a restart sits in a live
# status forever with nothing behind it, and retrying that is the only way to
# rescue it - so retry deliberately accepts live statuses. A job that really is
# running looks identical in the database but has a task that will keep
# writing, and starting a second pipeline on it means two runs interleaving
# their writes to the same job, transcript, clips and exports.
#
# This set is per process, which matches how the app runs: the GPU lock and the
# event bus are in-process too, so a second worker would break more than this.
# After a restart it is empty, which is exactly right - nothing is running.
_live_pipelines: set[str] = set()


def is_pipeline_running(job_id: str) -> bool:
    return job_id in _live_pipelines


def claim_pipeline(job_id: str) -> bool:
    """Claim a job for a pipeline about to start; True if this caller won it.

    Checking and claiming happen together with no await in between, so two
    retries arriving at once cannot both pass. A caller that starts a request
    before the task exists must claim here and release again if it fails to
    launch, or the job would stay unretryable.

    Winning the claim also drops any cancel left over from an earlier run. The
    check between stages is what normally consumes one, and there is no check
    after the last stage, so a job cancelled during its final stage keeps the
    flag for the life of the process. Without clearing it here the next run
    would inherit it and stop at its first check having done nothing. The claim
    is the safe moment: a cancel arriving after it belongs to the new run.
    """
    if job_id in _live_pipelines:
        return False
    _live_pipelines.add(job_id)
    _cancelled_jobs.discard(job_id)
    return True


def release_pipeline(job_id: str) -> None:
    """Give up a claim, for a caller that claimed but never started a run."""
    _live_pipelines.discard(job_id)


@contextmanager
def running_pipeline(job_id: str):
    """Mark a job as having a live pipeline for the duration of the run.

    Takes over a claim the caller already made rather than making a second one,
    so the job stays claimed continuously from the request handler through to
    the end of the run. Cleared on the way out however the run ends, because a
    crashed run that stayed registered would leave its job permanently
    unretryable - turning a transient failure into a stuck job.
    """
    _live_pipelines.add(job_id)
    try:
        yield
    finally:
        _live_pipelines.discard(job_id)


def request_cancel(job_id: str) -> None:
    """Signal that a job should be cancelled; checked between stages."""
    _cancelled_jobs.add(job_id)


def is_cancel_pending(job_id: str) -> bool:
    """True when a cancel has been asked for but the run has not noticed yet.

    The check happens between stages, so a job cancelled during a long stage
    keeps running for as long as that stage takes. Callers use this to say
    which of the two a still-live run is: working, or stopping.
    """
    return job_id in _cancelled_jobs


def _make_cancel_check(job_id: str) -> Callable[[], None]:
    def check() -> None:
        if job_id in _cancelled_jobs:
            _cancelled_jobs.discard(job_id)
            raise JobCancelledError("Job was cancelled by user")
    return check


# ---------- injectable collaborators ----------

def _configured_model_size() -> str:
    from app.config import settings

    return settings.whisper_model_size


def _configured_runtime() -> tuple[str, str]:
    from app.services.transcriber import active_runtime

    return active_runtime()


@dataclass
class PipelineDeps:
    """Everything the pipeline calls out to. Default values come from
    :func:`default_deps`; tests pass fakes."""

    downloader: Any
    transcriber: Any
    analyzer: Any
    cropper: Any
    captioner: Any
    audio_mixer: Any
    overlay: Any
    exporter: Any
    merger: Any
    run_in_thread: Callable[..., Awaitable[Any]]
    run_transcription_in_thread: Callable[..., Awaitable[Any]]
    storage_backend_factory: Callable[[], Any]
    session_maker: Any
    publish: Callable[[str, str, dict], None]
    data_dir: Path

    # Which Whisper model this run transcribes with. Part of what identifies a
    # stored transcript, so a deployment that changes it stops reading the
    # entries the old one wrote - which is the whole invalidation story.
    whisper_model_size: str = field(default_factory=_configured_model_size)
    # What transcription is really running on, asked *after* a transcript is
    # produced so a CPU fallback is reported as a CPU fallback. Recorded as
    # metadata on a stored transcript and nothing more: it is deliberately not
    # part of the identity.
    transcription_runtime: Callable[[], tuple[str, str]] = _configured_runtime

    # The other thread pool, for the calls that spend their time waiting on
    # somebody else's machine rather than on this one's cores: the download and
    # the three analyses. Defaulted rather than required because a fake for it
    # is a fake for a pool, not for a stage - a test that wants to see the
    # download or the analysis fakes its downloader or its analyzer.
    run_remote_in_thread: Callable[..., Awaitable[Any]] = _run_remote_in_thread

    # Who cuts a clip's poster still. Part of ``RenderDeps``, which this is
    # structurally a superset of, and defaulted here for the same reason it is
    # there: a clip with no poster still plays.
    thumbnailer: Any = ffmpeg_utils


def default_deps() -> PipelineDeps:
    from app.config import settings
    from app.database import AsyncSessionLocal
    from app.event_bus import event_bus
    from app.services import (
        analyzer,
        audio_mixer,
        captioner,
        cropper,
        downloader,
        exporter,
        merger,
    )
    from app.services import overlay as overlay_service
    from app.services import transcriber as transcriber_service
    from app.services.storage import get_storage_backend
    from app.worker import (
        run_in_thread,
        run_remote_in_thread,
        run_transcription_in_thread,
    )

    return PipelineDeps(
        downloader=downloader,
        transcriber=transcriber_service,
        analyzer=analyzer,
        cropper=cropper,
        captioner=captioner,
        audio_mixer=audio_mixer,
        overlay=overlay_service,
        exporter=exporter,
        merger=merger,
        run_in_thread=run_in_thread,
        run_remote_in_thread=run_remote_in_thread,
        run_transcription_in_thread=run_transcription_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=AsyncSessionLocal,
        publish=event_bus.publish,
        data_dir=settings.data_dir,
        whisper_model_size=settings.whisper_model_size,
    )


# ---------- unified clip-source model ----------

@dataclass
class ClipSource:
    """A clip to produce: one or more time segments plus metadata.

    Standard mode produces ``ClipSource``\\ s with a single segment; story mode
    produces ``ClipSource``\\ s with multiple segments to be stitched. The
    per-clip pipeline operates on this shape uniformly.
    """

    index: int
    name: str
    title: str
    description: str
    segments: list[tuple[float, float]]
    virality_score: int
    reasoning: str
    transition: str | None = None
    max_export_duration: float | None = None

    @property
    def overall_start(self) -> float:
        """The earliest source time the clip touches.

        Segments play in the order they were arranged, which need not be
        chronological, so the outer bound is the smallest start rather than the
        first one.
        """
        return min(start for start, _ in self.segments)

    @property
    def overall_end(self) -> float:
        """The latest source time the clip touches. See ``overall_start``."""
        return max(end for _, end in self.segments)

    @property
    def total_duration(self) -> float:
        return sum(end - start for start, end in self.segments)


# ---------- per-run context ----------

@dataclass
class PipelineContext:
    job_id: str
    source: str
    deps: PipelineDeps

    job_dir: Path
    clips_dir: Path
    video_path: Path
    transcript_path: Path

    target_platforms: list[str] = field(default_factory=list)
    # Which video this job is about, who it belongs to, and which tenant's
    # workspace it lives in. Together these say which stored transcript the run
    # may reuse and where it would file one; see ``transcript_identity``.
    source_key: str | None = None
    job_user_id: str = ""
    job_tenant_id: str | None = None
    # Transcribe again whatever is already lying about, and replace what is
    # stored with the result. See ``JobRecord.force_transcribe``.
    force_transcribe: bool = False
    job_mode: str = "ai"
    manual_segments_raw: str | None = None
    prompt_version_id: str | None = None
    job_user_prompt: str | None = None
    custom_system_prompt: str | None = None
    custom_user_prompt: str | None = None
    min_clip_duration: int = 15
    max_clip_duration: int = 60
    caption_style: dict | None = None
    audio_config: dict | None = None
    overlay_config: dict | None = None
    story_config: dict | None = None
    title_prefix: str | None = None

    stage_timings: dict[str, float] = field(default_factory=dict)
    transcript: Transcript | None = None
    clip_sources: list[ClipSource] = field(default_factory=list)

    reporter: ProgressReporter | None = None
    check_cancelled: Callable[[], None] = field(default=lambda: None)

    @classmethod
    def for_job(cls, job_id: str, source: str, deps: PipelineDeps) -> "PipelineContext":
        job_dir = deps.data_dir / "jobs" / job_id
        clips_dir = job_dir / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        ctx = cls(
            job_id=job_id,
            source=source,
            deps=deps,
            job_dir=job_dir,
            clips_dir=clips_dir,
            video_path=job_dir / "source.mp4",
            transcript_path=job_dir / "transcript.json",
        )
        ctx.reporter = _build_reporter(ctx)
        return ctx

    @property
    def transcript_identity(self):
        """Which stored transcript this run may reuse, or ``None`` for none.

        ``None`` covers every job whose video we cannot name - including all of
        those made before source keys were recorded. Such a job neither reads
        nor writes a stored transcript and otherwise runs exactly as it always
        did.
        """
        from app.services.transcript_cache import identity_for

        return identity_for(
            self.source_key,
            model_size=self.deps.whisper_model_size,
            user_id=self.job_user_id,
            tenant_id=self.job_tenant_id,
        )


# ---------- internal helpers ----------

def _format_mb(bytes_val: int) -> str:
    return f"{bytes_val / (1024 * 1024):.1f} MB"


async def _save(deps: PipelineDeps, job_id: str, **kwargs) -> None:
    from app.job_repository import update_job

    async with deps.session_maker() as db:
        await update_job(db, job_id, **kwargs)
        await db.commit()


def _build_reporter(ctx: PipelineContext) -> ProgressReporter:
    async def save(job_id, **kwargs):
        await _save(ctx.deps, job_id, **kwargs)

    return ProgressReporter(
        ctx.job_id,
        publish=ctx.deps.publish,
        save=save,
    )


def _manual_clip_sources(segments_json: str) -> list[ClipSource]:
    """Turn a manual selection into the clips it describes.

    Ranges carrying the same ``group`` form one multi-segment clip, in the order
    the user arranged them - which need not be chronological, since someone may
    deliberately want a later moment first. A range with no group is its own
    clip, which is what every manual selection did before grouping existed.
    """
    raw = json.loads(segments_json)

    ordered_groups: list[str] = []
    grouped: dict[str, list[dict]] = {}
    first_position: dict[str, int] = {}
    singles: list[tuple[int, dict]] = []

    for position, seg in enumerate(raw):
        group = seg.get("group")
        if group is None:
            singles.append((position, seg))
            continue
        if group not in grouped:
            grouped[group] = []
            first_position[group] = position
            ordered_groups.append(group)
        grouped[group].append(seg)

    # A group takes the place of its first range, so a job mixing grouped and
    # ungrouped selections keeps the order the user sees.
    placed: list[tuple[int, list[dict]]] = [(pos, [seg]) for pos, seg in singles]
    for group in ordered_groups:
        placed.append((first_position[group], grouped[group]))
    placed.sort(key=lambda item: item[0])

    sources: list[ClipSource] = []
    for index, (_, members) in enumerate(placed):
        head = members[0]
        sources.append(
            ClipSource(
                index=index,
                name=f"clip_{index + 1:03d}",
                title=head.get("title", f"Clip {index + 1}"),
                description=head.get("description", "Manually selected segment"),
                segments=[(float(m["start"]), float(m["end"])) for m in members],
                virality_score=5,
                reasoning="Manually selected by user",
            )
        )
    return sources


async def _load_job_config(ctx: PipelineContext) -> None:
    """Read job_record and prompt version into the context."""
    from app.db_models import PromptVersion
    from app.job_repository import get_job_config

    async with ctx.deps.session_maker() as db:
        job_record = await get_job_config(db, ctx.job_id)
        if job_record is None:
            raise RuntimeError(f"Job not found: {ctx.job_id}")
        ctx.target_platforms = (
            job_record.platforms.split(",")
            if job_record.platforms
            else ["instagram", "youtube", "tiktok"]
        )
        ctx.source_key = getattr(job_record, "source_key", None)
        ctx.job_user_id = job_record.user_id
        # A job's tenant is its project's. A job outside a tenant's project -
        # personal, or with no project at all - belongs to the person who made
        # it, and nothing filed on its behalf may be visible any wider.
        ctx.job_tenant_id = job_record.project.tenant_id if job_record.project else None
        ctx.force_transcribe = bool(getattr(job_record, "force_transcribe", False))
        ctx.job_mode = getattr(job_record, "mode", None) or "ai"
        ctx.manual_segments_raw = getattr(job_record, "manual_segments", None)
        ctx.prompt_version_id = getattr(job_record, "prompt_version_id", None)
        ctx.job_user_prompt = getattr(job_record, "user_prompt", None)
        ctx.custom_user_prompt = ctx.job_user_prompt
        caption_raw = getattr(job_record, "caption_style", None)
        ctx.caption_style = json.loads(caption_raw) if caption_raw else None
        audio_raw = getattr(job_record, "audio_config", None)
        ctx.audio_config = json.loads(audio_raw) if audio_raw else None
        overlay_raw = getattr(job_record, "overlay_config", None)
        ctx.overlay_config = json.loads(overlay_raw) if overlay_raw else None
        story_raw = getattr(job_record, "story_config", None)
        ctx.story_config = json.loads(story_raw) if story_raw else None
        ctx.title_prefix = getattr(job_record, "title_prefix", None)

    if ctx.job_mode in ("ai", "scene", "story") and ctx.prompt_version_id:
        async with ctx.deps.session_maker() as db:
            result = await db.execute(
                select(PromptVersion).where(PromptVersion.id == ctx.prompt_version_id)
            )
            pv = result.scalar_one_or_none()
            if pv:
                ctx.custom_system_prompt = pv.system_prompt
                ctx.min_clip_duration = pv.min_clip_duration
                ctx.max_clip_duration = pv.max_clip_duration
                if not ctx.custom_user_prompt and pv.user_prompt:
                    ctx.custom_user_prompt = pv.user_prompt


# ---------- stage implementations ----------

@dataclass
class DownloadStage:
    """Get this job the video it is about, fetching it only if nobody else is.

    Three places are tried, in this order:

    1. This job's own stored ``source.mp4``, which is what makes a retry of a
       job cost nothing at this stage.
    2. The video another run of this same video is downloading right now. An
       A/B test and a batch start every one of their jobs in the same instant,
       so step 1 misses for all of them; without this they would each pull the
       same several hundred megabytes across the internet in parallel. See
       ``source_download.one_download``.
    3. The internet.
    """

    name: str = "download"

    async def run(self, ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.services import source_download, storage_keys
        from app.services.storage import download_in_thread

        if not ctx.source.startswith("http"):
            return

        # Cache-check: try to fetch an existing source.mp4 from storage
        await download_in_thread(
            ctx.deps.storage_backend_factory(),
            storage_keys.job_source(ctx.job_id),
            ctx.video_path,
        )
        if ctx.video_path.exists():
            size = ctx.video_path.stat().st_size
            reporter.emit(
                "progress",
                {
                    "step": "download",
                    "percent": 100,
                    "message": f"Using existing source video ({_format_mb(size)}, skipped download)",
                },
            )
            return

        async def on_wait_for_another_job() -> None:
            await reporter.set_status("downloading")
            await reporter.progress(
                step="download",
                percent=0,
                message=(
                    "Another job is already downloading this video - "
                    "waiting for it rather than fetching it again..."
                ),
            )

        async with source_download.one_download(
            ctx.source_key, on_wait=on_wait_for_another_job
        ) as production:
            shared = production.ready
            if shared is not None and await source_download.copy_for(
                shared, ctx.video_path
            ):
                video_title, file_size_bytes = shared.title, shared.size_bytes
                reused = True
            else:
                await reporter.set_status("downloading")
                await reporter.progress(
                    step="download", percent=0, message="Downloading video..."
                )
                _, video_title, file_size_bytes = await ctx.deps.run_remote_in_thread(
                    ctx.deps.downloader.download_video,
                    ctx.source,
                    ctx.video_path,
                    ctx.job_id,
                )
                reused = False
                # Handed over as soon as the file is whole, and before this run
                # stores its own copy, so anyone waiting starts their copy
                # rather than waiting out an upload that is nothing to do with
                # them.
                production.produced(
                    source_download.DownloadedSource(
                        path=ctx.video_path,
                        title=video_title,
                        size_bytes=file_size_bytes,
                    )
                )

        await self._store_for_job(ctx, video_title, file_size_bytes, reused=reused)

    @staticmethod
    async def _store_for_job(
        ctx: PipelineContext,
        video_title: str | None,
        file_size_bytes: int,
        *,
        reused: bool,
    ) -> None:
        """File this job's own copy of the video, and title the job from it."""
        from app.job_repository import set_title_if_empty
        from app.services import storage_keys
        from app.services.storage import upload_in_thread

        # Auto-fill title from YouTube if the user didn't set one
        if video_title:
            title = f"{ctx.title_prefix} {video_title}" if ctx.title_prefix else video_title
            async with ctx.deps.session_maker() as db:
                await set_title_if_empty(db, ctx.job_id, title)
                await db.commit()

        await upload_in_thread(
            ctx.deps.storage_backend_factory(),
            ctx.video_path,
            storage_keys.job_source(ctx.job_id),
        )
        how = (
            "Another job downloaded this video while this one waited"
            if reused
            else "Download complete"
        )
        await ctx.reporter.progress(
            step="download",
            percent=100,
            message=f"{how} ({_format_mb(file_size_bytes)})",
        )


@dataclass
class TranscribeStage:
    """Get this job a transcript, transcribing only if there is no other way.

    Four places are tried, in this order:

    1. This job's own transcript. It comes first because a user can correct a
       transcript through the update endpoint, and those corrections are a
       property of *this job*, not of the video. Anything shared would throw
       them away.
    2. A stored transcript of the same video by the same model. This is what
       makes a second submission of a link and a retry with a different prompt
       cost nothing on the GPU.
    3. The transcript another run of this same video is producing right now. A
       batch and an A/B test start every one of their jobs in the same instant,
       so step 2 misses for all of them; without this they would all queue for
       the GPU and transcribe identical audio in turn. Whoever gets there first
       transcribes, and the rest wait on that one result - out of the GPU queue,
       so unrelated jobs are not stuck behind them either.
    4. Whisper.

    A job asked to force transcription skips all three of those. Somebody
    ticks that box having seen a transcript that is wrong, and every transcript
    already lying about for this video came from the run that produced the
    wrong one - including this job's own, corrections and all.
    """

    name: str = "transcribe"

    async def run(self, ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.services import storage_keys, transcript_cache
        from app.services.storage import download_in_thread

        storage = ctx.deps.storage_backend_factory()

        identity = ctx.transcript_identity

        if not ctx.force_transcribe:
            await download_in_thread(
                storage, storage_keys.job_transcript(ctx.job_id), ctx.transcript_path
            )
            ctx.transcript = await json_io.read_model(
                ctx.transcript_path, Transcript
            )
            if ctx.transcript is not None:
                reporter.emit(
                    "progress",
                    {
                        "step": "transcribe",
                        "percent": 35,
                        "message": f"Using this job's existing transcript (skipped transcription) - {len(ctx.transcript.segments)} segments",
                        "video_duration": ctx.transcript.duration,
                    },
                )
                return

            if identity is not None:
                reused = await transcript_cache.fetch(
                    identity,
                    session_maker=ctx.deps.session_maker,
                    storage=storage,
                    data_dir=ctx.deps.data_dir,
                )
                if reused is not None:
                    ctx.transcript = reused
                    # Copy it into this job before going on. Everything
                    # downstream - the transcript endpoint, translation, a later
                    # run of this same job - reads the job's own file, and the
                    # copy is what makes a reused transcript indistinguishable
                    # from a fresh one to all of them. The copy travels one way
                    # only: edits made to it never reach the shared entry.
                    await self._save_for_job(ctx, storage)
                    reporter.emit(
                        "progress",
                        {
                            "step": "transcribe",
                            "percent": 35,
                            "message": f"Reusing this video's transcript from an earlier job (skipped transcription) - {len(reused.segments)} segments",
                            "video_duration": reused.duration,
                        },
                    )
                    return

        # Transcription is serialised on one GPU, so a job can sit in a queue
        # for minutes before any work starts. Announcing "transcribing" up
        # front made a five minute wait look exactly like five minutes of work.
        queued_at: list[float] = []

        async def on_queued() -> None:
            queued_at.append(time.monotonic())
            await reporter.set_status("waiting_for_gpu")
            await reporter.progress(
                step="transcribe",
                percent=15,
                message="Waiting for the GPU - another job is transcribing...",
            )

        def record_wait() -> None:
            # Waiting is recorded separately, or the transcribe figure reads as
            # work when most of it may have been queueing for the GPU or
            # waiting on another job's transcription of the same video.
            if queued_at:
                ctx.stage_timings["waiting_for_gpu"] = round(
                    time.monotonic() - queued_at[0], 3
                )

        async def on_started() -> None:
            record_wait()
            await reporter.set_status("transcribing")
            await reporter.progress(
                step="transcribe",
                percent=18,
                message=(
                    "Transcribing from scratch at your request "
                    "(ignoring any transcript already stored)..."
                    if ctx.force_transcribe
                    else "Transcribing audio (this may take a while)..."
                ),
            )

        async def on_wait_for_another_job() -> None:
            queued_at.append(time.monotonic())
            await reporter.set_status("waiting_for_gpu")
            await reporter.progress(
                step="transcribe",
                percent=15,
                message=(
                    "Another job is already transcribing this video - "
                    "waiting for it rather than transcribing it again..."
                ),
            )

        # A forced run neither joins another run's transcription nor lets one
        # join its own: it exists because somebody distrusts every transcript
        # already lying about for this video, and a shared one is exactly that.
        sharable = None if ctx.force_transcribe else identity

        async with transcript_cache.one_transcription(
            sharable, on_wait=on_wait_for_another_job
        ) as production:
            if production.ready is not None:
                ctx.transcript = production.ready
                record_wait()
                await self._save_for_job(ctx, storage)
                reporter.emit(
                    "progress",
                    {
                        "step": "transcribe",
                        "percent": 35,
                        "message": (
                            "Another job transcribed this video while this one waited "
                            f"(skipped transcription) - {len(ctx.transcript.segments)} segments"
                        ),
                        "video_duration": ctx.transcript.duration,
                    },
                )
                return

            ctx.transcript = await ctx.deps.run_transcription_in_thread(
                ctx.deps.transcriber.transcribe,
                ctx.video_path,
                ctx.job_dir,
                check_cancelled=ctx.check_cancelled,
                on_queued=on_queued,
                on_started=on_started,
            )
            await self._save_for_job(ctx, storage)

            # Filed the moment transcription succeeds, rather than at the end
            # of the run. The transcript is valid whether or not a later stage
            # fails or the user cancels - and a cancel part-way through is
            # exactly when keeping the expensive work matters most.
            if identity is not None:
                device, compute_type = ctx.deps.transcription_runtime()
                await transcript_cache.store(
                    ctx.transcript,
                    identity,
                    session_maker=ctx.deps.session_maker,
                    storage=storage,
                    data_dir=ctx.deps.data_dir,
                    device=device,
                    compute_type=compute_type,
                    # A forced run exists to correct what is stored, so its
                    # transcript takes the place of the entry it ignored.
                    replace=ctx.force_transcribe,
                )

            # Handed to anyone waiting only after it is filed, so a job that
            # joins a moment too late for the hand-off finds the stored entry
            # rather than falling through to the GPU.
            production.produced(ctx.transcript)

        # A forced run says so at the end as well as at the start, because the
        # finished job page is where somebody goes to check that the transcript
        # they distrusted really was produced again rather than reused.
        how = (
            " - transcribed from scratch at your request" if ctx.force_transcribe else ""
        )
        reporter.emit(
            "progress",
            {
                "step": "transcribe",
                "percent": 35,
                "message": f"Transcription complete{how} ({len(ctx.transcript.segments)} segments)",
                "video_duration": ctx.transcript.duration,
            },
        )

    @staticmethod
    async def _save_for_job(ctx: PipelineContext, storage) -> None:
        """Write this job's own copy of the transcript it is going to use."""
        from app.services import storage_keys
        from app.services.storage import upload_in_thread

        await json_io.write_model(ctx.transcript_path, ctx.transcript)
        await upload_in_thread(
            storage, ctx.transcript_path, storage_keys.job_transcript(ctx.job_id)
        )


@dataclass
class AnalyzeStage:
    """Dispatches on job_mode (manual / scene / story / ai) and produces
    ``ctx.clip_sources``."""

    name: str = "analyze"

    async def run(self, ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        if ctx.job_mode == "manual" and ctx.manual_segments_raw:
            await self._manual(ctx)
        elif ctx.job_mode == "scene":
            await self._scene(ctx)
        elif ctx.job_mode == "story":
            await self._story(ctx)
        else:
            await self._ai(ctx)

    @staticmethod
    async def _manual(ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        reporter.emit(
            "progress",
            {"step": "analyze", "percent": 50, "message": "Using manually defined clip segments..."},
        )
        ctx.clip_sources = _manual_clip_sources(ctx.manual_segments_raw)

    @staticmethod
    async def _scene(ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.job_repository import update_job
        from app.services.scene_detector import detect_scenes, write_scene_thumbnails

        reporter.emit(
            "progress",
            {"step": "scene_detection", "percent": 36, "message": "Detecting scenes in video..."},
        )
        scenes = await ctx.deps.run_in_thread(detect_scenes, ctx.video_path, "adaptive")

        for scene in scenes:
            excerpt = ""
            for seg in ctx.transcript.segments:
                if seg.end > scene["start_time"] and seg.start < scene["end_time"]:
                    excerpt += seg.text.strip() + " "
            scene["description"] = excerpt.strip()[:200]

        await write_scene_thumbnails(
            ctx.video_path,
            scenes,
            ctx.job_dir / "scenes",
            ctx.job_id,
            run_in_thread=ctx.deps.run_in_thread,
            storage=ctx.deps.storage_backend_factory(),
        )

        async with ctx.deps.session_maker() as db:
            await update_job(db, ctx.job_id, scene_data=json.dumps(scenes))
            await db.commit()

        reporter.emit(
            "progress",
            {
                "step": "scene_detection",
                "percent": 42,
                "message": f"Detected {len(scenes)} scenes, analyzing with AI...",
            },
        )
        await reporter.set_status("analyzing")
        suggestions = await ctx.deps.run_remote_in_thread(
            ctx.deps.analyzer.analyze_scenes,
            scenes,
            ctx.transcript,
            ctx.custom_system_prompt,
            ctx.min_clip_duration,
            ctx.max_clip_duration,
            ctx.custom_user_prompt,
        )
        reporter.emit(
            "progress",
            {
                "step": "analyze",
                "percent": 50,
                "message": f"Selected {len(suggestions)} clips from {len(scenes)} scenes",
            },
        )
        ctx.clip_sources = _standard_clip_sources(suggestions)

    @staticmethod
    async def _story(ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        story_min = ctx.story_config.get("min_duration", 60) if ctx.story_config else 60
        story_max = ctx.story_config.get("max_duration", 180) if ctx.story_config else 180

        await reporter.set_status("analyzing")
        reporter.emit(
            "progress",
            {"step": "analyze", "percent": 40, "message": "AI analyzing transcript for story arcs..."},
        )
        stories = await ctx.deps.run_remote_in_thread(
            ctx.deps.analyzer.analyze_story,
            ctx.transcript,
            ctx.custom_system_prompt,
            story_min,
            story_max,
            ctx.custom_user_prompt,
        )
        reporter.emit(
            "progress",
            {"step": "analyze", "percent": 50, "message": f"Found {len(stories)} story arcs"},
        )
        ctx.clip_sources = _story_clip_sources(stories, story_max)

    @staticmethod
    async def _ai(ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        await reporter.set_status("analyzing")
        reporter.emit(
            "progress",
            {"step": "analyze", "percent": 40, "message": "AI analyzing transcript for best clips..."},
        )
        suggestions = await ctx.deps.run_remote_in_thread(
            ctx.deps.analyzer.analyze_transcript,
            ctx.transcript,
            ctx.custom_system_prompt,
            ctx.min_clip_duration,
            ctx.max_clip_duration,
            ctx.custom_user_prompt,
        )
        reporter.emit(
            "progress",
            {"step": "analyze", "percent": 50, "message": f"Found {len(suggestions)} potential clips"},
        )
        ctx.clip_sources = _standard_clip_sources(suggestions)


def _standard_clip_sources(suggestions: list[ClipSuggestion]) -> list[ClipSource]:
    out: list[ClipSource] = []
    for i, s in enumerate(suggestions):
        out.append(
            ClipSource(
                index=i,
                name=f"clip_{i + 1:03d}",
                title=s.title,
                description=s.description,
                segments=[(s.start_time, s.end_time)],
                virality_score=s.virality_score,
                reasoning=s.reasoning,
            )
        )
    return out


def _story_clip_sources(stories: list[StorySuggestion], max_dur: float) -> list[ClipSource]:
    out: list[ClipSource] = []
    for i, story in enumerate(stories):
        out.append(
            ClipSource(
                index=i,
                name=f"story_{i + 1:03d}",
                title=story.title,
                description=story.description,
                segments=[(seg.start_time, seg.end_time) for seg in story.segments],
                virality_score=story.virality_score,
                reasoning=story.reasoning,
                transition=story.transition,
                max_export_duration=max_dur,
            )
        )
    return out


@dataclass
class ProcessClipsStage:
    """Per-clip pipeline: extract → crop → caption → merge → mix → overlays →
    export → save. Unified across story and standard modes."""

    name: str = "process_clips"

    async def run(self, ctx: PipelineContext) -> None:
        total = len(ctx.clip_sources)
        for i, source in enumerate(ctx.clip_sources):
            ctx.check_cancelled()
            base_progress = 50 + (i / max(total, 1)) * 45
            await self._process_one(ctx, source, total, int(base_progress))

    @staticmethod
    async def _process_one(
        ctx: PipelineContext,
        source: ClipSource,
        total: int,
        base_progress: int,
    ) -> None:
        reporter = ctx.reporter
        from app.clip_repository import add_clip
        from app.services.clip_renderer import RenderRequest, render_clip

        deps = ctx.deps
        clip_num = source.index + 1
        multi_segment = len(source.segments) > 1
        kind_label = "story" if multi_segment else "clip"

        # Translate the renderer's semantic steps into pipeline progress: a DB
        # status transition for the major phases plus an SSE progress event with
        # this clip's percentage band.
        status_for = {
            "crop": "cropping",
            "caption": "captioning",
            "merging": "merging",
            "export_start": "exporting",
        }
        percent_for = {
            "crop": base_progress,
            "caption": base_progress + 5,
            "caption_skipped": base_progress + 10,
            "merging": base_progress + 8,
            "mixing": base_progress + 10,
            "overlays": base_progress + 11,
            "export_start": base_progress + 12,
            "export": base_progress + 13,
        }

        async def on_step(step: str, message: str) -> None:
            status = status_for.get(step)
            if status:
                await reporter.set_status(status)
            emit_step = "export" if step == "export_start" else step
            emit_step = "caption" if emit_step == "caption_skipped" else emit_step
            reporter.emit(
                "progress",
                {
                    "step": emit_step,
                    "percent": percent_for.get(step, base_progress),
                    "message": f"{kind_label.capitalize()} {clip_num}/{total}: {message}",
                },
            )

        request = RenderRequest(
            job_id=ctx.job_id,
            name=source.name,
            clips_dir=ctx.clips_dir,
            source_video=ctx.video_path,
            segments=source.segments,
            platforms=ctx.target_platforms,
            transcript=ctx.transcript,
            caption_enabled=not (ctx.caption_style and ctx.caption_style.get("disabled")),
            caption_style=ctx.caption_style,
            audio_config=ctx.audio_config,
            overlay_config=ctx.overlay_config,
            transition=source.transition or "cut",
            max_export_duration=source.max_export_duration,
        )
        result = await render_clip(deps, request, on_step=on_step)

        # Persist the clip record (persistence stays with the pipeline)
        clip_data = {
            "index": source.index,
            "artifact_name": source.name,
            "segments": json.dumps(
                [{"start": s, "end": e} for s, e in source.segments]
            ),
            "title": source.title,
            "description": source.description,
            "start_time": source.overall_start,
            "end_time": source.overall_end,
            "duration": source.total_duration,
            "virality_score": source.virality_score,
            "reasoning": source.reasoning,
            "preview_url": result.preview_url,
            "poster_url": result.poster_url,
            "edit_base_filename": result.edit_base.name,
            "exports": result.exports,
        }
        async with deps.session_maker() as db:
            await add_clip(db, ctx.job_id, clip_data)
            await db.commit()

        reporter.emit("clip_ready", {"clip_index": source.index, "title": source.title})


# ---------- the shell ----------

async def run_pipeline(job_id: str, source: str, *, deps: PipelineDeps | None = None) -> None:
    """Run the full video-to-clips pipeline.

    Args:
        job_id: The job to process.
        source: A YouTube URL or local file path.
        deps: Injectable collaborators. Defaults to :func:`default_deps`. Tests
            pass fakes for the service modules and storage to exercise the
            assembled pipeline without touching ffmpeg / Whisper / OpenAI.
    """
    with running_pipeline(job_id):
        await _run_pipeline_inner(job_id, source, deps)


async def _run_pipeline_inner(job_id: str, source: str, deps) -> None:
    deps = deps or default_deps()
    ctx = PipelineContext.for_job(job_id, source, deps)
    reporter = ctx.reporter
    check_cancelled = _make_cancel_check(job_id)
    ctx.check_cancelled = check_cancelled

    try:
        await _save(deps, job_id, started_at=datetime.now(timezone.utc))
        await _load_job_config(ctx)

        stages: list[Stage] = [
            DownloadStage(),
            TranscribeStage(),
            AnalyzeStage(),
            ProcessClipsStage(),
        ]
        # Written as each stage finishes rather than at the end, so a job that
        # fails or is cancelled still says how far it got and where the time
        # went - which is when the timings are most worth having.
        async def record_timing(stage_name: str, seconds: float) -> None:
            ctx.stage_timings[stage_name] = round(seconds, 3)
            await _save(deps, job_id, stage_timings=json.dumps(ctx.stage_timings))

        await run_stages(
            stages, ctx,
            check_cancelled=check_cancelled,
            on_stage_finished=record_timing,
        )

        await _save(
            deps,
            job_id,
            status="complete",
            progress_percent=100,
            progress_message="All clips generated successfully",
            finished_at=datetime.now(timezone.utc),
        )
        reporter.emit("complete", {"total_clips": len(ctx.clip_sources)})

    except JobCancelledError:
        await _save(
            deps,
            job_id,
            status="cancelled",
            error="Cancelled by user",
            finished_at=datetime.now(timezone.utc),
        )
        reporter.emit("error", {"message": "Job cancelled by user"})
    except Exception as e:  # noqa: BLE001
        await _save(
            deps,
            job_id,
            status="failed",
            error=str(e),
            finished_at=datetime.now(timezone.utc),
        )
        reporter.emit("error", {"message": str(e), "traceback": traceback.format_exc()})
