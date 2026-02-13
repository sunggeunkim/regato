import json
import traceback
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal
from app.db_models import PromptVersion
from app.event_bus import event_bus
from app.job_repository import add_clip, get_job, update_job
from app.models import Clip, ClipExport, ClipSuggestion, Platform
from app.services import analyzer, captioner, cropper, downloader, extractor, exporter
from app.services import transcriber as transcriber_service
from app.worker import run_in_thread

# Cancellation registry: set of job IDs that should be cancelled
_cancelled_jobs: set[str] = set()


class JobCancelledError(Exception):
    pass


def request_cancel(job_id: str):
    """Signal that a job should be cancelled."""
    _cancelled_jobs.add(job_id)


def _check_cancelled(job_id: str):
    """Raise JobCancelledError if the job has been cancelled."""
    if job_id in _cancelled_jobs:
        _cancelled_jobs.discard(job_id)
        raise JobCancelledError("Job was cancelled by user")


def _emit(job_id: str, event: str, data: dict):
    event_bus.publish(job_id, event, data)


async def _save(job_id: str, **kwargs):
    async with AsyncSessionLocal() as db:
        await update_job(db, job_id, **kwargs)
        await db.commit()


def _manual_segments_to_suggestions(segments_json: str) -> list[ClipSuggestion]:
    """Convert manual segment JSON into ClipSuggestion objects."""
    segments = json.loads(segments_json)
    suggestions = []
    for i, seg in enumerate(segments):
        suggestions.append(ClipSuggestion(
            start_time=float(seg["start"]),
            end_time=float(seg["end"]),
            title=seg.get("title", f"Clip {i + 1}"),
            description=seg.get("description", "Manually selected segment"),
            virality_score=5,
            reasoning="Manually selected by user",
        ))
    return suggestions


async def run_pipeline(job_id: str, source: str):
    """Run the full video-to-shorts pipeline."""
    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Read job record including mode, prompt, and platform settings
        async with AsyncSessionLocal() as db:
            job_record = await get_job(db, job_id)
            target_platforms = job_record.platforms.split(",") if job_record and job_record.platforms else ["instagram", "youtube", "tiktok"]
            job_mode = getattr(job_record, "mode", None) or "ai"
            manual_segments_raw = getattr(job_record, "manual_segments", None)
            prompt_version_id = getattr(job_record, "prompt_version_id", None)

        # Load prompt version if AI mode with custom prompt
        custom_system_prompt = None
        min_clip_duration = 15
        max_clip_duration = 60
        if job_mode == "ai" and prompt_version_id:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(PromptVersion).where(PromptVersion.id == prompt_version_id)
                )
                pv = result.scalar_one_or_none()
                if pv:
                    custom_system_prompt = pv.system_prompt
                    min_clip_duration = pv.min_clip_duration
                    max_clip_duration = pv.max_clip_duration

        # Step 1: Download (if YouTube URL)
        video_path = job_dir / "source.mp4"

        if source.startswith("http"):
            _check_cancelled(job_id)
            await _save(job_id, status="downloading")
            _emit(job_id, "progress", {
                "step": "download", "percent": 0,
                "message": "Downloading video...",
            })
            _, video_title = await run_in_thread(
                downloader.download_video, source, video_path, job_id
            )

            # Auto-fill title from YouTube if not set by user
            if video_title:
                async with AsyncSessionLocal() as db:
                    job_record = await get_job(db, job_id)
                    if job_record and not job_record.title:
                        await update_job(db, job_id, title=video_title)
                        await db.commit()

            _emit(job_id, "progress", {
                "step": "download", "percent": 100,
                "message": "Download complete",
            })

        # Step 2: Transcribe (needed for captions in both modes)
        _check_cancelled(job_id)
        await _save(job_id, status="transcribing")
        _emit(job_id, "progress", {
            "step": "transcribe", "percent": 15,
            "message": "Transcribing audio (this may take a while)...",
        })
        transcript = await run_in_thread(
            transcriber_service.transcribe, video_path, job_dir
        )
        (job_dir / "transcript.json").write_text(
            transcript.model_dump_json(indent=2)
        )
        _emit(job_id, "progress", {
            "step": "transcribe", "percent": 35,
            "message": f"Transcription complete ({len(transcript.segments)} segments)",
        })

        # Step 3: Analyze or use manual segments
        _check_cancelled(job_id)
        if job_mode == "manual" and manual_segments_raw:
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": "Using manually defined clip segments...",
            })
            suggestions = _manual_segments_to_suggestions(manual_segments_raw)
        else:
            await _save(job_id, status="analyzing")
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 40,
                "message": "AI analyzing transcript for best clips...",
            })
            suggestions = await run_in_thread(
                analyzer.analyze_transcript,
                transcript,
                custom_system_prompt,
                min_clip_duration,
                max_clip_duration,
            )
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": f"Found {len(suggestions)} potential clips",
            })

        # Steps 4-7: Process each clip
        total_clips = len(suggestions)

        for i, suggestion in enumerate(suggestions):
            _check_cancelled(job_id)

            clip_num = i + 1
            clip_name = f"clip_{clip_num:03d}"
            base_progress = 50 + (i / max(total_clips, 1)) * 45

            # Extract
            await _save(job_id, status="extracting")
            _emit(job_id, "progress", {
                "step": "extract",
                "percent": int(base_progress),
                "message": f"Extracting clip {clip_num}/{total_clips}...",
            })
            raw_path = clips_dir / f"{clip_name}_raw.mp4"
            await run_in_thread(
                extractor.extract_clip,
                video_path, suggestion.start_time, suggestion.end_time, raw_path,
            )

            # Crop to vertical
            await _save(job_id, status="cropping")
            _emit(job_id, "progress", {
                "step": "crop",
                "percent": int(base_progress + 5),
                "message": f"Cropping clip {clip_num} to vertical...",
            })
            cropped_path = clips_dir / f"{clip_name}_cropped.mp4"
            await run_in_thread(
                cropper.crop_to_vertical, raw_path, cropped_path
            )

            # Burn captions
            await _save(job_id, status="captioning")
            _emit(job_id, "progress", {
                "step": "caption",
                "percent": int(base_progress + 10),
                "message": f"Adding captions to clip {clip_num}...",
            })
            clip_words = transcript.get_words_in_range(
                suggestion.start_time, suggestion.end_time
            )
            captioned_path = clips_dir / f"{clip_name}_captioned.mp4"
            await run_in_thread(
                captioner.burn_captions, cropped_path, clip_words, captioned_path
            )

            # Export for each platform
            await _save(job_id, status="exporting")
            exports = []
            for platform in target_platforms:
                _emit(job_id, "progress", {
                    "step": "export",
                    "percent": int(base_progress + 13),
                    "message": f"Exporting clip {clip_num} for {platform}...",
                })
                export_filename = f"{clip_name}_{platform}.mp4"
                export_path = clips_dir / export_filename
                await run_in_thread(
                    exporter.export_for_platform,
                    captioned_path, platform, export_path,
                )
                file_size = export_path.stat().st_size if export_path.exists() else 0
                exports.append({
                    "platform": platform,
                    "filename": export_filename,
                    "file_size_bytes": file_size,
                    "download_url": f"/api/clips/{job_id}/{export_filename}",
                })

            # Save clip to database
            clip_data = {
                "index": i,
                "title": suggestion.title,
                "description": suggestion.description,
                "start_time": suggestion.start_time,
                "end_time": suggestion.end_time,
                "duration": suggestion.end_time - suggestion.start_time,
                "virality_score": suggestion.virality_score,
                "reasoning": suggestion.reasoning,
                "preview_url": f"/api/clips/{job_id}/{clip_name}_captioned.mp4",
                "exports": exports,
            }
            async with AsyncSessionLocal() as db:
                await add_clip(db, job_id, clip_data)
                await db.commit()

            _emit(job_id, "clip_ready", {
                "clip_index": i,
                "title": suggestion.title,
            })

        # Done
        await _save(job_id, status="complete", progress_percent=100,
                     progress_message="All clips generated successfully")
        _emit(job_id, "complete", {"total_clips": total_clips})

    except JobCancelledError:
        await _save(job_id, status="cancelled", error="Cancelled by user")
        _emit(job_id, "error", {"message": "Job cancelled by user"})
    except Exception as e:
        await _save(job_id, status="failed", error=str(e))
        _emit(job_id, "error", {
            "message": str(e),
            "traceback": traceback.format_exc(),
        })
