import asyncio
import traceback
from pathlib import Path

from app.config import settings
from app.event_bus import event_bus
from app.models import Clip, ClipExport, Job, JobStatus, JobStore, Platform
from app.services import analyzer, captioner, cropper, downloader, extractor, exporter
from app.services import transcriber as transcriber_service
from app.worker import run_in_thread

job_store = JobStore(settings.data_dir)


def _emit(job_id: str, event: str, data: dict):
    event_bus.publish(job_id, event, data)


async def run_pipeline(job_id: str, source: str):
    """Run the full video-to-shorts pipeline."""
    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    job = job_store.load(job_id)

    try:
        # Step 1: Download (if YouTube URL)
        video_path = job_dir / "source.mp4"

        if source.startswith("http"):
            job.status = JobStatus.DOWNLOADING
            job_store.save(job)
            _emit(job_id, "progress", {
                "step": "download", "percent": 0,
                "message": "Downloading video...",
            })
            await run_in_thread(
                downloader.download_video, source, video_path, job_id
            )
            _emit(job_id, "progress", {
                "step": "download", "percent": 100,
                "message": "Download complete",
            })

        # Step 2: Transcribe
        job.status = JobStatus.TRANSCRIBING
        job_store.save(job)
        _emit(job_id, "progress", {
            "step": "transcribe", "percent": 15,
            "message": "Transcribing audio (this may take a while)...",
        })
        transcript = await run_in_thread(
            transcriber_service.transcribe, video_path, job_dir
        )
        # Save transcript
        (job_dir / "transcript.json").write_text(
            transcript.model_dump_json(indent=2)
        )
        _emit(job_id, "progress", {
            "step": "transcribe", "percent": 35,
            "message": f"Transcription complete ({len(transcript.segments)} segments)",
        })

        # Step 3: Analyze
        job.status = JobStatus.ANALYZING
        job_store.save(job)
        _emit(job_id, "progress", {
            "step": "analyze", "percent": 40,
            "message": "AI analyzing transcript for best clips...",
        })
        suggestions = await run_in_thread(
            analyzer.analyze_transcript, transcript
        )
        _emit(job_id, "progress", {
            "step": "analyze", "percent": 50,
            "message": f"Found {len(suggestions)} potential clips",
        })

        # Steps 4-7: Process each clip
        total_clips = len(suggestions)
        job.clips = []

        for i, suggestion in enumerate(suggestions):
            clip_num = i + 1
            clip_name = f"clip_{clip_num:03d}"
            base_progress = 50 + (i / max(total_clips, 1)) * 45

            # Extract
            job.status = JobStatus.EXTRACTING
            job_store.save(job)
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
            job.status = JobStatus.CROPPING
            job_store.save(job)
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
            job.status = JobStatus.CAPTIONING
            job_store.save(job)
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
            job.status = JobStatus.EXPORTING
            job_store.save(job)
            exports = []
            for platform in ["instagram", "youtube", "tiktok"]:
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
                exports.append(
                    ClipExport(
                        platform=Platform(platform),
                        filename=export_filename,
                        file_size_bytes=file_size,
                        download_url=f"/api/clips/{job_id}/{export_filename}",
                    )
                )

            clip = Clip(
                index=i,
                title=suggestion.title,
                description=suggestion.description,
                start_time=suggestion.start_time,
                end_time=suggestion.end_time,
                duration=suggestion.end_time - suggestion.start_time,
                virality_score=suggestion.virality_score,
                reasoning=suggestion.reasoning,
                exports=exports,
                preview_url=f"/api/clips/{job_id}/{clip_name}_captioned.mp4",
            )
            job.clips.append(clip)
            job_store.save(job)

            _emit(job_id, "clip_ready", {
                "clip_index": i,
                "title": suggestion.title,
            })

        # Done
        job.status = JobStatus.COMPLETE
        job.progress_percent = 100
        job.progress_message = "All clips generated successfully"
        job_store.save(job)
        _emit(job_id, "complete", {"total_clips": total_clips})

    except Exception as e:
        job.status = JobStatus.FAILED
        job.error = str(e)
        job_store.save(job)
        _emit(job_id, "error", {
            "message": str(e),
            "traceback": traceback.format_exc(),
        })
