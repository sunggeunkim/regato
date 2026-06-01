"""Video-to-clips pipeline.

The orchestrator is a fold over Stage objects. Each Stage carries the dual
emit-to-event-bus + save-to-job-record pattern via a ProgressReporter. Story
mode and standard mode share a single per-clip code path by treating both as
``ClipSource`` instances (1 segment vs N segments).

External surface (do not change without updating callers in routes/jobs.py):

- ``run_pipeline(job_id, source)``
- ``request_cancel(job_id)``
- ``JobCancelledError``
"""

import json
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from app.models import ClipSuggestion, StorySuggestion, Transcript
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
    "run_pipeline",
    "default_deps",
]


# ---------- cancellation registry (preserved external surface) ----------

_cancelled_jobs: set[str] = set()


def request_cancel(job_id: str) -> None:
    """Signal that a job should be cancelled; checked between stages."""
    _cancelled_jobs.add(job_id)


def _make_cancel_check(job_id: str) -> Callable[[], None]:
    def check() -> None:
        if job_id in _cancelled_jobs:
            _cancelled_jobs.discard(job_id)
            raise JobCancelledError("Job was cancelled by user")
    return check


# ---------- injectable collaborators ----------

@dataclass
class PipelineDeps:
    """Everything the pipeline calls out to. Default values come from
    :func:`default_deps`; tests pass fakes."""

    downloader: Any
    transcriber: Any
    analyzer: Any
    extractor: Any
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
        extractor,
        exporter,
        merger,
    )
    from app.services import overlay as overlay_service
    from app.services import transcriber as transcriber_service
    from app.services.storage import get_storage_backend
    from app.worker import run_in_thread, run_transcription_in_thread

    return PipelineDeps(
        downloader=downloader,
        transcriber=transcriber_service,
        analyzer=analyzer,
        extractor=extractor,
        cropper=cropper,
        captioner=captioner,
        audio_mixer=audio_mixer,
        overlay=overlay_service,
        exporter=exporter,
        merger=merger,
        run_in_thread=run_in_thread,
        run_transcription_in_thread=run_transcription_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=AsyncSessionLocal,
        publish=event_bus.publish,
        data_dir=settings.data_dir,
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
        return self.segments[0][0]

    @property
    def overall_end(self) -> float:
        return self.segments[-1][1]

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


async def _resolve_audio_track(deps: PipelineDeps, track_id: str) -> Path | None:
    from app.db_models import AudioTrack
    from app.services import storage_keys

    async with deps.session_maker() as db:
        result = await db.execute(select(AudioTrack).where(AudioTrack.id == track_id))
        track = result.scalar_one_or_none()
        if track:
            local_path = (
                deps.data_dir / "projects" / track.project_id / "audio" / track.filename
            )
            deps.storage_backend_factory().download(
                storage_keys.project_audio(track.project_id, track.filename), local_path
            )
            return local_path
    return None


async def _resolve_overlay(
    deps: PipelineDeps, overlay_id: str | None, duration: float
) -> tuple[Path | None, str | None, float]:
    from app.db_models import Overlay
    from app.services import storage_keys

    if not overlay_id:
        return None, None, duration
    async with deps.session_maker() as db:
        result = await db.execute(select(Overlay).where(Overlay.id == overlay_id))
        ov = result.scalar_one_or_none()
        if ov:
            path = deps.data_dir / "projects" / ov.project_id / "overlays" / ov.filename
            deps.storage_backend_factory().download(
                storage_keys.project_overlay(ov.project_id, ov.filename), path
            )
            return path, ov.media_type, (
                ov.duration if ov.media_type == "video" else duration
            )
    return None, None, duration


def _manual_segments_to_suggestions(segments_json: str) -> list[ClipSuggestion]:
    segments = json.loads(segments_json)
    suggestions = []
    for i, seg in enumerate(segments):
        suggestions.append(
            ClipSuggestion(
                start_time=float(seg["start"]),
                end_time=float(seg["end"]),
                title=seg.get("title", f"Clip {i + 1}"),
                description=seg.get("description", "Manually selected segment"),
                virality_score=5,
                reasoning="Manually selected by user",
            )
        )
    return suggestions


async def _load_job_config(ctx: PipelineContext) -> None:
    """Read job_record and prompt version into the context."""
    from app.db_models import PromptVersion
    from app.job_repository import get_job

    async with ctx.deps.session_maker() as db:
        job_record = await get_job(db, ctx.job_id)
        if job_record is None:
            raise RuntimeError(f"Job not found: {ctx.job_id}")
        ctx.target_platforms = (
            job_record.platforms.split(",")
            if job_record.platforms
            else ["instagram", "youtube", "tiktok"]
        )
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
    name: str = "download"

    async def run(self, ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.job_repository import get_job, update_job
        from app.services import storage_keys

        if not ctx.source.startswith("http"):
            return

        # Cache-check: try to fetch an existing source.mp4 from storage
        ctx.deps.storage_backend_factory().download(
            storage_keys.job_source(ctx.job_id), ctx.video_path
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

        await reporter.set_status("downloading")
        await reporter.progress(step="download", percent=0, message="Downloading video...")
        _, video_title, file_size_bytes = await ctx.deps.run_in_thread(
            ctx.deps.downloader.download_video,
            ctx.source,
            ctx.video_path,
            ctx.job_id,
        )

        # Auto-fill title from YouTube if the user didn't set one
        if video_title:
            title = f"{ctx.title_prefix} {video_title}" if ctx.title_prefix else video_title
            async with ctx.deps.session_maker() as db:
                job_record = await get_job(db, ctx.job_id)
                if job_record and not job_record.title:
                    await update_job(db, ctx.job_id, title=title)
                    await db.commit()

        ctx.deps.storage_backend_factory().upload(
            ctx.video_path, storage_keys.job_source(ctx.job_id)
        )
        await reporter.progress(
            step="download",
            percent=100,
            message=f"Download complete ({_format_mb(file_size_bytes)})",
        )


@dataclass
class TranscribeStage:
    name: str = "transcribe"

    async def run(self, ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.services import storage_keys

        ctx.deps.storage_backend_factory().download(
            storage_keys.job_transcript(ctx.job_id), ctx.transcript_path
        )
        if ctx.transcript_path.exists():
            ctx.transcript = Transcript.model_validate_json(ctx.transcript_path.read_text())
            reporter.emit(
                "progress",
                {
                    "step": "transcribe",
                    "percent": 35,
                    "message": f"Using existing transcript (skipped transcription) - {len(ctx.transcript.segments)} segments",
                    "video_duration": ctx.transcript.duration,
                },
            )
            return

        await reporter.set_status("transcribing")
        reporter.emit(
            "progress",
            {
                "step": "transcribe",
                "percent": 15,
                "message": "Transcribing audio (this may take a while)...",
            },
        )
        ctx.transcript = await ctx.deps.run_transcription_in_thread(
            ctx.deps.transcriber.transcribe, ctx.video_path, ctx.job_dir
        )
        ctx.transcript_path.write_text(ctx.transcript.model_dump_json(indent=2))
        ctx.deps.storage_backend_factory().upload(
            ctx.transcript_path, storage_keys.job_transcript(ctx.job_id)
        )
        reporter.emit(
            "progress",
            {
                "step": "transcribe",
                "percent": 35,
                "message": f"Transcription complete ({len(ctx.transcript.segments)} segments)",
                "video_duration": ctx.transcript.duration,
            },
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
        suggestions = _manual_segments_to_suggestions(ctx.manual_segments_raw)
        ctx.clip_sources = _standard_clip_sources(suggestions)

    @staticmethod
    async def _scene(ctx: PipelineContext) -> None:
        reporter = ctx.reporter
        from app.job_repository import update_job
        from app.services import storage_keys
        from app.services.scene_detector import detect_scenes, extract_scene_thumbnail

        reporter.emit(
            "progress",
            {"step": "scene_detection", "percent": 36, "message": "Detecting scenes in video..."},
        )
        scenes = await ctx.deps.run_in_thread(detect_scenes, ctx.video_path, "adaptive")

        scenes_dir = ctx.job_dir / "scenes"
        scenes_dir.mkdir(parents=True, exist_ok=True)
        for i, scene in enumerate(scenes):
            excerpt = ""
            for seg in ctx.transcript.segments:
                if seg.end > scene["start_time"] and seg.start < scene["end_time"]:
                    excerpt += seg.text.strip() + " "
            scene["description"] = excerpt.strip()[:200]
            thumb_path = scenes_dir / f"scene_{i:03d}.jpg"
            mid = (scene["start_time"] + scene["end_time"]) / 2
            try:
                await ctx.deps.run_in_thread(
                    extract_scene_thumbnail, ctx.video_path, mid, thumb_path
                )
                ctx.deps.storage_backend_factory().upload(
                    thumb_path, storage_keys.job_scene_thumb(ctx.job_id, i)
                )
            except Exception:
                pass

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
        suggestions = await ctx.deps.run_in_thread(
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
        stories = await ctx.deps.run_in_thread(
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
        suggestions = await ctx.deps.run_in_thread(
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
        from app.services import storage_keys

        deps = ctx.deps
        clip_num = source.index + 1
        multi_segment = len(source.segments) > 1
        kind_label = "story" if multi_segment else "clip"

        # Step A: extract + crop + caption per segment
        segment_outputs: list[Path] = []
        for seg_idx, (seg_start, seg_end) in enumerate(source.segments):
            seg_suffix = f"_seg{seg_idx:02d}" if multi_segment else ""
            seg_name = f"{source.name}{seg_suffix}"

            await reporter.set_status("extracting")
            reporter.emit(
                "progress",
                {
                    "step": "extract",
                    "percent": base_progress,
                    "message": (
                        f"Extracting {kind_label} {clip_num}/{total}"
                        + (f", segment {seg_idx + 1}/{len(source.segments)}" if multi_segment else "")
                        + "..."
                    ),
                },
            )
            raw_path = ctx.clips_dir / f"{seg_name}_raw.mp4"
            await deps.run_in_thread(
                deps.extractor.extract_clip, ctx.video_path, seg_start, seg_end, raw_path,
            )

            await reporter.set_status("cropping")
            reporter.emit(
                "progress",
                {
                    "step": "crop",
                    "percent": base_progress + 3,
                    "message": f"Cropping {kind_label} {clip_num}"
                    + (f", segment {seg_idx + 1}" if multi_segment else "")
                    + "...",
                },
            )
            cropped_path = ctx.clips_dir / f"{seg_name}_cropped.mp4"
            await deps.run_in_thread(deps.cropper.crop_to_vertical, raw_path, cropped_path)
            if not multi_segment:
                deps.storage_backend_factory().upload(
                    cropped_path, storage_keys.clip_cropped(ctx.job_id, source.name)
                )

            caption_enabled = not (ctx.caption_style and ctx.caption_style.get("disabled"))
            if caption_enabled:
                await reporter.set_status("captioning")
                reporter.emit(
                    "progress",
                    {
                        "step": "caption",
                        "percent": base_progress + 5,
                        "message": f"Captioning {kind_label} {clip_num}"
                        + (f", segment {seg_idx + 1}" if multi_segment else "")
                        + "...",
                    },
                )
                words = ctx.transcript.get_words_in_range(seg_start, seg_end)
                captioned_path = ctx.clips_dir / f"{seg_name}_captioned.mp4"
                await deps.run_in_thread(
                    deps.captioner.burn_captions,
                    cropped_path,
                    words,
                    captioned_path,
                    ctx.caption_style,
                )
                segment_outputs.append(captioned_path)
            else:
                reporter.emit(
                    "progress",
                    {
                        "step": "caption",
                        "percent": base_progress + 10,
                        "message": f"Skipping caption burn-in for {kind_label} {clip_num} (disabled)...",
                    },
                )
                segment_outputs.append(cropped_path)

        # Step B: merge if multi-segment, otherwise use the single output
        if multi_segment:
            await reporter.set_status("merging")
            reporter.emit(
                "progress",
                {
                    "step": "merging",
                    "percent": base_progress + 8,
                    "message": f"Merging {len(segment_outputs)} segments for {kind_label} {clip_num}...",
                },
            )
            merged_path = ctx.clips_dir / f"{source.name}_merged.mp4"
            await deps.run_in_thread(
                deps.merger.merge_clips, segment_outputs, merged_path, source.transition or "cut",
            )
            export_source_path = merged_path
        else:
            export_source_path = segment_outputs[0]

        deps.storage_backend_factory().upload(
            export_source_path, storage_keys.clip_captioned(ctx.job_id, source.name)
        )

        # Step C: optional background music mix
        if ctx.audio_config and ctx.audio_config.get("audio_track_id"):
            audio_track_path = await _resolve_audio_track(deps, ctx.audio_config["audio_track_id"])
            if audio_track_path and audio_track_path.exists():
                reporter.emit(
                    "progress",
                    {
                        "step": "mixing",
                        "percent": base_progress + 10,
                        "message": f"Adding background music to {kind_label} {clip_num}...",
                    },
                )
                mixed_path = ctx.clips_dir / f"{source.name}_mixed.mp4"
                await deps.run_in_thread(
                    deps.audio_mixer.mix_audio,
                    export_source_path,
                    audio_track_path,
                    mixed_path,
                    ctx.audio_config.get("volume", 0.15),
                    ctx.audio_config.get("fade_in_seconds", 1.0),
                    ctx.audio_config.get("fade_out_seconds", 1.0),
                )
                export_source_path = mixed_path

        # Step D: optional intro/outro overlays
        if ctx.overlay_config:
            intro_path, intro_media, intro_dur = await _resolve_overlay(
                deps,
                ctx.overlay_config.get("intro_overlay_id"),
                ctx.overlay_config.get("intro_duration", 2.0),
            )
            outro_path, outro_media, outro_dur = await _resolve_overlay(
                deps,
                ctx.overlay_config.get("outro_overlay_id"),
                ctx.overlay_config.get("outro_duration", 3.0),
            )
            if intro_path or outro_path:
                reporter.emit(
                    "progress",
                    {
                        "step": "overlays",
                        "percent": base_progress + 11,
                        "message": f"Adding intro/outro to {kind_label} {clip_num}...",
                    },
                )
                overlaid_path = ctx.clips_dir / f"{source.name}_overlaid.mp4"
                await deps.run_in_thread(
                    deps.overlay.apply_overlays,
                    export_source_path,
                    overlaid_path,
                    intro_path,
                    intro_media,
                    intro_dur,
                    outro_path,
                    outro_media,
                    outro_dur,
                )
                export_source_path = overlaid_path

        # Step E: export per platform
        await reporter.set_status(
            "exporting",
            progress_percent=base_progress + 12,
            progress_message=f"Starting export for {kind_label} {clip_num}...",
        )
        reporter.emit(
            "progress",
            {
                "step": "export",
                "percent": base_progress + 12,
                "message": f"Starting export for {kind_label} {clip_num}...",
            },
        )
        exports: list[dict] = []
        for platform in ctx.target_platforms:
            reporter.emit(
                "progress",
                {
                    "step": "export",
                    "percent": base_progress + 13,
                    "message": f"Exporting {kind_label} {clip_num} for {platform}...",
                },
            )
            export_filename = f"{source.name}_{platform}.mp4"
            export_path = ctx.clips_dir / export_filename
            export_args = [deps.exporter.export_for_platform, export_source_path, platform, export_path]
            if source.max_export_duration is not None:
                export_args.append(source.max_export_duration)
            await deps.run_in_thread(*export_args)
            file_size = export_path.stat().st_size if export_path.exists() else 0
            deps.storage_backend_factory().upload(
                export_path, storage_keys.clip_export(ctx.job_id, export_filename)
            )
            exports.append(
                {
                    "platform": platform,
                    "filename": export_filename,
                    "file_size_bytes": file_size,
                    "download_url": f"/api/clips/{ctx.job_id}/{export_filename}",
                }
            )

        # Step F: persist the clip record
        clip_data = {
            "index": source.index,
            "title": source.title,
            "description": source.description,
            "start_time": source.overall_start,
            "end_time": source.overall_end,
            "duration": source.total_duration,
            "virality_score": source.virality_score,
            "reasoning": source.reasoning,
            "preview_url": f"/api/clips/{ctx.job_id}/{source.name}_captioned.mp4",
            "exports": exports,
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
        await run_stages(stages, ctx, check_cancelled=check_cancelled)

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
