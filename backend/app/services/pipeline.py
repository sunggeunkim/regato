import json
import subprocess
import traceback
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal
from app.db_models import AudioTrack, Overlay, PromptVersion
from app.event_bus import event_bus
from app.job_repository import add_clip, get_job, update_job
from app.models import Clip, ClipExport, ClipSuggestion, Platform, StorySuggestion
from app.services import analyzer, audio_mixer, captioner, cropper, downloader, extractor, exporter, merger, overlay as overlay_service
from app.services import transcriber as transcriber_service
from app.services import storage_keys
from app.services.storage import get_storage_backend
from app.worker import run_in_thread, run_transcription_in_thread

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


def _format_mb(bytes_val: int) -> str:
    """Format bytes as MB string."""
    return f"{bytes_val / (1024 * 1024):.1f} MB"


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


async def _resolve_audio_track(track_id: str) -> Path | None:
    """Look up an audio track file path by ID."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(AudioTrack).where(AudioTrack.id == track_id)
        )
        track = result.scalar_one_or_none()
        if track:
            local_path = settings.data_dir / "projects" / track.project_id / "audio" / track.filename
            get_storage_backend().download(storage_keys.project_audio(track.project_id, track.filename), local_path)
            return local_path
    return None


async def _resolve_overlay(overlay_id: str | None, duration: float) -> tuple[Path | None, str | None, float]:
    """Look up an overlay file path by ID. Returns (path, media_type, duration)."""
    if not overlay_id:
        return None, None, duration
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Overlay).where(Overlay.id == overlay_id)
        )
        ov = result.scalar_one_or_none()
        if ov:
            path = settings.data_dir / "projects" / ov.project_id / "overlays" / ov.filename
            get_storage_backend().download(storage_keys.project_overlay(ov.project_id, ov.filename), path)
            return path, ov.media_type, ov.duration if ov.media_type == "video" else duration
    return None, None, duration


async def run_pipeline(job_id: str, source: str):
    """Run the full video-to-clips pipeline."""
    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Set pipeline start timestamp
        await _save(job_id, started_at=datetime.now(timezone.utc))

        # Read job record including mode, prompt, and platform settings
        async with AsyncSessionLocal() as db:
            job_record = await get_job(db, job_id)
            target_platforms = job_record.platforms.split(",") if job_record and job_record.platforms else ["instagram", "youtube", "tiktok"]
            job_mode = getattr(job_record, "mode", None) or "ai"
            manual_segments_raw = getattr(job_record, "manual_segments", None)
            prompt_version_id = getattr(job_record, "prompt_version_id", None)
            job_user_prompt = getattr(job_record, "user_prompt", None)
            caption_style_raw = getattr(job_record, "caption_style", None)
            caption_style = json.loads(caption_style_raw) if caption_style_raw else None
            audio_config_raw = getattr(job_record, "audio_config", None)
            audio_config = json.loads(audio_config_raw) if audio_config_raw else None
            overlay_config_raw = getattr(job_record, "overlay_config", None)
            overlay_config = json.loads(overlay_config_raw) if overlay_config_raw else None
            story_config_raw = getattr(job_record, "story_config", None)
            story_config = json.loads(story_config_raw) if story_config_raw else None
            title_prefix = getattr(job_record, "title_prefix", None)

        # Load prompt version if AI or scene mode with custom prompt
        custom_system_prompt = None
        custom_user_prompt = job_user_prompt
        min_clip_duration = 15
        max_clip_duration = 60
        if job_mode in ("ai", "scene", "story") and prompt_version_id:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(PromptVersion).where(PromptVersion.id == prompt_version_id)
                )
                pv = result.scalar_one_or_none()
                if pv:
                    custom_system_prompt = pv.system_prompt
                    min_clip_duration = pv.min_clip_duration
                    max_clip_duration = pv.max_clip_duration
                    # Use job-level user_prompt if set, otherwise fall back to prompt version's user_prompt
                    if not custom_user_prompt and pv.user_prompt:
                        custom_user_prompt = pv.user_prompt

        # Step 1: Download (if YouTube URL)
        video_path = job_dir / "source.mp4"

        if source.startswith("http"):
            # Skip download if source video already exists (retry optimization)
            get_storage_backend().download(storage_keys.job_source(job_id), video_path)

            if video_path.exists():
                file_size_bytes = video_path.stat().st_size
                _emit(job_id, "progress", {
                    "step": "download", "percent": 100,
                    "message": f"Using existing source video ({_format_mb(file_size_bytes)}, skipped download)",
                })
            else:
                _check_cancelled(job_id)
                await _save(job_id, status="downloading")
                _emit(job_id, "progress", {
                    "step": "download", "percent": 0,
                    "message": "Downloading video...",
                })
                _, video_title, file_size_bytes = await run_in_thread(
                    downloader.download_video, source, video_path, job_id
                )

                # Auto-fill title from YouTube if not set by user
                if video_title:
                    if title_prefix:
                        video_title = f"{title_prefix} {video_title}"
                    async with AsyncSessionLocal() as db:
                        job_record = await get_job(db, job_id)
                        if job_record and not job_record.title:
                            await update_job(db, job_id, title=video_title)
                            await db.commit()

                get_storage_backend().upload(video_path, storage_keys.job_source(job_id))

                _emit(job_id, "progress", {
                    "step": "download", "percent": 100,
                    "message": f"Download complete ({_format_mb(file_size_bytes)})",
                })

        # Step 2: Transcribe (needed for captions in both modes)
        _check_cancelled(job_id)
        transcript_path = job_dir / "transcript.json"

        # Skip transcription if transcript already exists (retry optimization)
        get_storage_backend().download(storage_keys.job_transcript(job_id), transcript_path)

        if transcript_path.exists():
            # Load existing transcript
            from app.models import Transcript
            transcript = Transcript.model_validate_json(transcript_path.read_text())
            _emit(job_id, "progress", {
                "step": "transcribe", "percent": 35,
                "message": f"Using existing transcript (skipped transcription) - {len(transcript.segments)} segments",
                "video_duration": transcript.duration,
            })
        else:
            await _save(job_id, status="transcribing")
            _emit(job_id, "progress", {
                "step": "transcribe", "percent": 15,
                "message": "Transcribing audio (this may take a while)...",
            })
            transcript = await run_transcription_in_thread(
                transcriber_service.transcribe, video_path, job_dir
            )
            transcript_path.write_text(transcript.model_dump_json(indent=2))
            get_storage_backend().upload(transcript_path, storage_keys.job_transcript(job_id))
            _emit(job_id, "progress", {
                "step": "transcribe", "percent": 35,
                "message": f"Transcription complete ({len(transcript.segments)} segments)",
                "video_duration": transcript.duration,
            })

        # Step 3: Analyze or use manual/scene segments
        _check_cancelled(job_id)
        if job_mode == "manual" and manual_segments_raw:
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": "Using manually defined clip segments...",
            })
            suggestions = _manual_segments_to_suggestions(manual_segments_raw)
        elif job_mode == "scene":
            # Scene mode: detect scenes, then use LLM to select best ones
            from app.services.scene_detector import detect_scenes as run_scene_detection, extract_scene_thumbnail

            _emit(job_id, "progress", {
                "step": "scene_detection", "percent": 36,
                "message": "Detecting scenes in video...",
            })
            scenes = await run_in_thread(
                run_scene_detection, video_path, "adaptive"
            )

            # Generate thumbnails and add descriptions for each scene
            scenes_dir = job_dir / "scenes"
            scenes_dir.mkdir(parents=True, exist_ok=True)
            for i, scene in enumerate(scenes):
                # Add transcript excerpt as description
                excerpt = ""
                for seg in transcript.segments:
                    if seg.end > scene["start_time"] and seg.start < scene["end_time"]:
                        excerpt += seg.text.strip() + " "
                scene["description"] = excerpt.strip()[:200]  # Limit to 200 chars

                # Generate thumbnail
                thumb_path = scenes_dir / f"scene_{i:03d}.jpg"
                mid_time = (scene["start_time"] + scene["end_time"]) / 2
                try:
                    await run_in_thread(
                        extract_scene_thumbnail, video_path, mid_time, thumb_path
                    )
                    get_storage_backend().upload(thumb_path, storage_keys.job_scene_thumb(job_id, i))
                except Exception:
                    pass  # Thumbnail generation is best-effort

            # Save scene data to job
            async with AsyncSessionLocal() as db:
                await update_job(db, job_id, scene_data=json.dumps(scenes))
                await db.commit()

            _emit(job_id, "progress", {
                "step": "scene_detection", "percent": 42,
                "message": f"Detected {len(scenes)} scenes, analyzing with AI...",
            })

            await _save(job_id, status="analyzing")
            suggestions = await run_in_thread(
                analyzer.analyze_scenes,
                scenes,
                transcript,
                custom_system_prompt,
                min_clip_duration,
                max_clip_duration,
                custom_user_prompt,
            )
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": f"Selected {len(suggestions)} clips from {len(scenes)} scenes",
            })
        elif job_mode == "story":
            # Story mode: use LLM to find narrative arcs
            story_min = story_config.get("min_duration", 60) if story_config else 60
            story_max = story_config.get("max_duration", 180) if story_config else 180

            await _save(job_id, status="analyzing")
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 40,
                "message": "AI analyzing transcript for story arcs...",
            })
            story_suggestions = await run_in_thread(
                analyzer.analyze_story,
                transcript,
                custom_system_prompt,
                story_min,
                story_max,
                custom_user_prompt,
            )
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": f"Found {len(story_suggestions)} story arcs",
            })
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
                custom_user_prompt,
            )
            _emit(job_id, "progress", {
                "step": "analyze", "percent": 50,
                "message": f"Found {len(suggestions)} potential clips",
            })

        # Steps 4-7: Process clips (story mode or standard clips)
        if job_mode == "story":
            total_clips = len(story_suggestions)
            story_max_dur = story_config.get("max_duration", 180) if story_config else 180

            for i, story in enumerate(story_suggestions):
                _check_cancelled(job_id)

                clip_num = i + 1
                clip_name = f"story_{clip_num:03d}"
                base_progress = 50 + (i / max(total_clips, 1)) * 45

                # Process each segment
                segment_captioned_paths = []
                for seg_idx, segment in enumerate(story.segments):
                    seg_name = f"{clip_name}_seg{seg_idx:02d}"

                    # Extract segment
                    await _save(job_id, status="extracting")
                    _emit(job_id, "progress", {
                        "step": "extract",
                        "percent": int(base_progress),
                        "message": f"Extracting story {clip_num}/{total_clips}, segment {seg_idx + 1}/{len(story.segments)}...",
                    })
                    raw_path = clips_dir / f"{seg_name}_raw.mp4"
                    await run_in_thread(
                        extractor.extract_clip,
                        video_path, segment.start_time, segment.end_time, raw_path,
                    )

                    # Crop segment to vertical
                    await _save(job_id, status="cropping")
                    _emit(job_id, "progress", {
                        "step": "crop",
                        "percent": int(base_progress + 3),
                        "message": f"Cropping story {clip_num}, segment {seg_idx + 1}...",
                    })
                    cropped_path = clips_dir / f"{seg_name}_cropped.mp4"
                    await run_in_thread(
                        cropper.crop_to_vertical, raw_path, cropped_path,
                    )

                    # Caption segment
                    caption_enabled = not (caption_style and caption_style.get("disabled"))
                    if caption_enabled:
                        await _save(job_id, status="captioning")
                        _emit(job_id, "progress", {
                            "step": "caption",
                            "percent": int(base_progress + 5),
                            "message": f"Captioning story {clip_num}, segment {seg_idx + 1}...",
                        })
                        seg_words = transcript.get_words_in_range(
                            segment.start_time, segment.end_time,
                        )
                        captioned_seg = clips_dir / f"{seg_name}_captioned.mp4"
                        await run_in_thread(
                            captioner.burn_captions, cropped_path, seg_words, captioned_seg,
                            caption_style,
                        )
                        segment_captioned_paths.append(captioned_seg)
                    else:
                        segment_captioned_paths.append(cropped_path)

                # Merge segments if multiple
                if len(segment_captioned_paths) > 1:
                    await _save(job_id, status="merging")
                    _emit(job_id, "progress", {
                        "step": "merging",
                        "percent": int(base_progress + 8),
                        "message": f"Merging {len(segment_captioned_paths)} segments for story {clip_num}...",
                    })
                    merged_path = clips_dir / f"{clip_name}_merged.mp4"
                    await run_in_thread(
                        merger.merge_clips,
                        segment_captioned_paths, merged_path, story.transition,
                    )
                    export_source = merged_path
                else:
                    export_source = segment_captioned_paths[0]

                get_storage_backend().upload(export_source, storage_keys.clip_captioned(job_id, clip_name))

                # Mix background music (if configured)
                if audio_config and audio_config.get("audio_track_id"):
                    audio_track_path = await _resolve_audio_track(audio_config["audio_track_id"])
                    if audio_track_path and audio_track_path.exists():
                        _emit(job_id, "progress", {
                            "step": "mixing",
                            "percent": int(base_progress + 10),
                            "message": f"Adding background music to story {clip_num}...",
                        })
                        mixed_path = clips_dir / f"{clip_name}_mixed.mp4"
                        await run_in_thread(
                            audio_mixer.mix_audio,
                            export_source,
                            audio_track_path,
                            mixed_path,
                            audio_config.get("volume", 0.15),
                            audio_config.get("fade_in_seconds", 1.0),
                            audio_config.get("fade_out_seconds", 1.0),
                        )
                        export_source = mixed_path

                # Apply intro/outro overlays (if configured)
                if overlay_config:
                    intro_path, intro_media_type, intro_dur = await _resolve_overlay(
                        overlay_config.get("intro_overlay_id"),
                        overlay_config.get("intro_duration", 2.0),
                    )
                    outro_path, outro_media_type, outro_dur = await _resolve_overlay(
                        overlay_config.get("outro_overlay_id"),
                        overlay_config.get("outro_duration", 3.0),
                    )
                    if intro_path or outro_path:
                        _emit(job_id, "progress", {
                            "step": "overlays",
                            "percent": int(base_progress + 11),
                            "message": f"Adding intro/outro to story {clip_num}...",
                        })
                        overlaid_path = clips_dir / f"{clip_name}_overlaid.mp4"
                        await run_in_thread(
                            overlay_service.apply_overlays,
                            export_source,
                            overlaid_path,
                            intro_path, intro_media_type, intro_dur,
                            outro_path, outro_media_type, outro_dur,
                        )
                        export_source = overlaid_path

                # Export for each platform with story max duration
                await _save(job_id, status="exporting", progress_percent=int(base_progress + 12),
                           progress_message=f"Starting export for story {clip_num}...")
                _emit(job_id, "progress", {
                    "step": "export",
                    "percent": int(base_progress + 12),
                    "message": f"Exporting story {clip_num}...",
                })
                exports = []
                for platform in target_platforms:
                    _emit(job_id, "progress", {
                        "step": "export",
                        "percent": int(base_progress + 13),
                        "message": f"Exporting story {clip_num} for {platform}...",
                    })
                    export_filename = f"{clip_name}_{platform}.mp4"
                    export_path = clips_dir / export_filename
                    await run_in_thread(
                        exporter.export_for_platform,
                        export_source, platform, export_path,
                        story_max_dur,
                    )
                    file_size = export_path.stat().st_size if export_path.exists() else 0
                    get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))
                    exports.append({
                        "platform": platform,
                        "filename": export_filename,
                        "file_size_bytes": file_size,
                        "download_url": f"/api/clips/{job_id}/{export_filename}",
                    })

                # Save clip record
                first_seg = story.segments[0]
                last_seg = story.segments[-1]
                total_duration = sum(s.end_time - s.start_time for s in story.segments)
                clip_data = {
                    "index": i,
                    "title": story.title,
                    "description": story.description,
                    "start_time": first_seg.start_time,
                    "end_time": last_seg.end_time,
                    "duration": total_duration,
                    "virality_score": story.virality_score,
                    "reasoning": story.reasoning,
                    "preview_url": f"/api/clips/{job_id}/{clip_name}_captioned.mp4",
                    "exports": exports,
                }
                async with AsyncSessionLocal() as db:
                    await add_clip(db, job_id, clip_data)
                    await db.commit()

                _emit(job_id, "clip_ready", {
                    "clip_index": i,
                    "title": story.title,
                })

        else:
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
                get_storage_backend().upload(cropped_path, storage_keys.clip_cropped(job_id, clip_name))

                # Generate captioned version (optional burn-in for download)
                captioned_path = clips_dir / f"{clip_name}_captioned.mp4"
                caption_enabled = not (caption_style and caption_style.get("disabled"))

                if caption_enabled:
                    await _save(job_id, status="captioning")
                    _emit(job_id, "progress", {
                        "step": "caption",
                        "percent": int(base_progress + 10),
                        "message": f"Generating captioned version of clip {clip_num}...",
                    })
                    clip_words = transcript.get_words_in_range(
                        suggestion.start_time, suggestion.end_time
                    )
                    await run_in_thread(
                        captioner.burn_captions, cropped_path, clip_words, captioned_path,
                        caption_style,
                    )
                    get_storage_backend().upload(captioned_path, storage_keys.clip_captioned(job_id, clip_name))
                else:
                    _emit(job_id, "progress", {
                        "step": "caption",
                        "percent": int(base_progress + 10),
                        "message": f"Skipping caption burn-in for clip {clip_num} (disabled)...",
                    })

                # Mix background music (if configured)
                # Note: We mix audio into the CLEAN version, not the captioned version
                export_source = cropped_path
                if audio_config and audio_config.get("audio_track_id"):
                    audio_track_path = await _resolve_audio_track(audio_config["audio_track_id"])
                    if audio_track_path and audio_track_path.exists():
                        _emit(job_id, "progress", {
                            "step": "mixing",
                            "percent": int(base_progress + 11),
                            "message": f"Adding background music to clip {clip_num}...",
                        })
                        mixed_path = clips_dir / f"{clip_name}_mixed.mp4"
                        await run_in_thread(
                            audio_mixer.mix_audio,
                            cropped_path,
                            audio_track_path,
                            mixed_path,
                            audio_config.get("volume", 0.15),
                            audio_config.get("fade_in_seconds", 1.0),
                            audio_config.get("fade_out_seconds", 1.0),
                        )
                        export_source = mixed_path

                # Apply intro/outro overlays (if configured)
                if overlay_config:
                    intro_path, intro_media_type, intro_dur = await _resolve_overlay(
                        overlay_config.get("intro_overlay_id"),
                        overlay_config.get("intro_duration", 2.0),
                    )
                    outro_path, outro_media_type, outro_dur = await _resolve_overlay(
                        overlay_config.get("outro_overlay_id"),
                        overlay_config.get("outro_duration", 3.0),
                    )
                    if intro_path or outro_path:
                        _emit(job_id, "progress", {
                            "step": "overlays",
                            "percent": int(base_progress + 12),
                            "message": f"Adding intro/outro to clip {clip_num}...",
                        })
                        overlaid_path = clips_dir / f"{clip_name}_overlaid.mp4"
                        await run_in_thread(
                            overlay_service.apply_overlays,
                            export_source,
                            overlaid_path,
                            intro_path, intro_media_type, intro_dur,
                            outro_path, outro_media_type, outro_dur,
                        )
                        export_source = overlaid_path

                # Export for each platform
                await _save(job_id, status="exporting", progress_percent=int(base_progress + 10),
                           progress_message=f"Starting export for clip {clip_num}...")
                _emit(job_id, "progress", {
                    "step": "export",
                    "percent": int(base_progress + 10),
                    "message": f"Starting export for clip {clip_num}...",
                })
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
                        export_source, platform, export_path,
                    )
                    file_size = export_path.stat().st_size if export_path.exists() else 0
                    get_storage_backend().upload(export_path, storage_keys.clip_export(job_id, export_filename))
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
                     progress_message="All clips generated successfully",
                     finished_at=datetime.now(timezone.utc))
        _emit(job_id, "complete", {"total_clips": total_clips})

    except JobCancelledError:
        await _save(job_id, status="cancelled", error="Cancelled by user",
                     finished_at=datetime.now(timezone.utc))
        _emit(job_id, "error", {"message": "Job cancelled by user"})
    except Exception as e:
        await _save(job_id, status="failed", error=str(e),
                     finished_at=datetime.now(timezone.utc))
        _emit(job_id, "error", {
            "message": str(e),
            "traceback": traceback.format_exc(),
        })
