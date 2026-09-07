import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Form
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app import analysis_model, caption_language
from app.auth import can_access_job, can_write_project, require_approved
from app.config import settings
from app.database import get_db, get_session_maker
from app.db_models import JobRecord, Project, PromptVersion, User
from app.event_bus import event_bus
from app.clip_repository import clear_clips
from app.job_repository import create_job, get_job, list_user_jobs, update_job
from app.models import JobOut
from app.services.pipeline import (
    claim_pipeline,
    is_cancel_pending,
    release_pipeline,
    request_cancel,
)
from app.services.source_cache import source_key_for_url
from app.services import storage_keys, upload_session
from app.services.storage import (
    copy_in_thread,
    delete_prefix_in_thread,
    download_in_thread,
    get_storage_backend,
    rmtree_in_thread,
    upload_in_thread,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def generate_version_title(original_title: str, new_version: int) -> str:
    """Generate title like 'v2 - Original Title'.

    Strips existing version prefixes:
    - "v2 - Old" -> "v3 - Old"
    - "Copy - Title" -> "v2 - Title"
    - "Copy 3 - Title" -> "v2 - Title"
    """
    import re
    base_title = original_title or "Untitled"
    # Strip existing version prefix
    base_title = re.sub(r'^v\d+\s*-\s*', '', base_title)
    # Strip copy prefix
    base_title = re.sub(r'^Copy\s*(\d+)?\s*-\s*', '', base_title)
    return f"v{new_version} - {base_title.strip()}"


_COPY_MARKER = re.compile(r"^Copy(?: \d+)? - ")


# asyncio holds only a weak reference to a task, so a pipeline whose only
# reference was the discarded return of create_task could be garbage collected
# mid-run. Holding them here until they finish keeps them alive.
_running_tasks: set = set()


def _launch(coro):
    task = asyncio.create_task(coro)
    _running_tasks.add(task)
    task.add_done_callback(_running_tasks.discard)
    return task


def _pipeline_deps(session_maker):
    """Pipeline collaborators bound to this request's session factory.

    A pipeline outlives the request that starts it, so it opens its own
    sessions. Taking the factory from the request rather than reaching for the
    module-level one keeps a background run pointed at the same database the
    request used, which is what makes these routes testable end to end.
    """
    import dataclasses

    from app.services.pipeline import default_deps

    return dataclasses.replace(default_deps(), session_maker=session_maker)


def _strip_copy_marker(title: str) -> str:
    """Return a title without any leading copy marker.

    The original job should not carry one, but a title edited by hand might,
    and stripping keeps a copy of a copy from nesting.
    """
    return _COPY_MARKER.sub("", title, count=1)


@router.get("/analysis-models")
async def list_analysis_models(user: User = Depends(require_approved)):
    """The models a job may be analysed with, and which one is the default.

    Served rather than mirrored in the browser: a second copy of this list
    would have to agree with this one, and it is the copy nobody tests.
    """
    return {
        "models": [
            {"id": m.id, "label": m.label, "blurb": m.blurb}
            for m in analysis_model.CATALOGUE
        ],
        "default": analysis_model.DEFAULT,
    }


@router.get("/caption-languages")
async def list_caption_languages(user: User = Depends(require_approved)):
    """The languages a job may caption in, and which one is the default.

    Served rather than mirrored in the browser: a second copy of this list
    would have to agree with this one, and it is the copy nobody tests.
    """
    return {
        "languages": [
            {"id": lang.id, "label": lang.label}
            for lang in caption_language.CATALOGUE
        ],
        "default": caption_language.DEFAULT,
    }


@router.post("/jobs")
async def create_job_endpoint(
    youtube_url: str | None = Form(default=None),
    # A video that arrived in chunks and is waiting to be claimed. Uploads
    # cannot arrive any other way: a whole video in one request is refused by
    # the proxy in front of this app long before it gets here.
    upload_id: str | None = Form(default=None),
    project_id: str | None = Form(default=None),
    title: str | None = Form(default=None),
    platforms: str | None = Form(default=None),
    mode: str = Form(default="ai"),
    manual_segments: str | None = Form(default=None),
    system_prompt: str | None = Form(default=None),
    user_prompt: str | None = Form(default=None),
    min_clip_duration: int | None = Form(default=None),
    max_clip_duration: int | None = Form(default=None),
    caption_style: str | None = Form(default=None),
    audio_config: str | None = Form(default=None),
    overlay_config: str | None = Form(default=None),
    story_config: str | None = Form(default=None),
    title_prefix: str | None = Form(default=None),
    # For a video whose stored transcript turned out to be wrong. Safe to offer
    # to anyone: a stored transcript is raw Whisper output at a given model
    # size and nothing else, so anyone re-transcribing the same video at the
    # same model produces an equally valid one.
    force_transcribe: bool = Form(default=False),
    # Which model reads this job's transcript and picks its clips. Refused here
    # rather than at the analyze stage, because that stage runs after the
    # download and the transcription and a typo would cost both. See ADR 0009.
    analysis_model_id: str | None = Form(default=None, alias="analysis_model"),
    # Language of the burned-in captions. Refused here rather than at
    # caption time, because that stage runs after download, transcription
    # and analysis and a typo would cost all three. See ADR 0010.
    caption_language_id: str | None = Form(default=None, alias="caption_language"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    if not youtube_url and not upload_id:
        raise HTTPException(status_code=400, detail="Provide youtube_url or upload_id")
    if youtube_url and upload_id:
        # A link and an upload are two different videos, and only the caller
        # knows which was meant. Picking one silently would either leave the
        # uploaded bytes unclaimed or fetch a video nobody asked for.
        raise HTTPException(
            status_code=400, detail="Provide youtube_url or upload_id, not both"
        )

    if youtube_url:
        from app.services.downloader import validate_url
        try:
            validate_url(youtube_url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")

    # Validate mode
    if mode not in ("ai", "manual", "scene", "story"):
        raise HTTPException(status_code=400, detail="mode must be 'ai', 'manual', 'scene', or 'story'")

    # Validate manual mode
    if mode == "manual":
        if not manual_segments:
            raise HTTPException(
                status_code=400,
                detail="manual_segments is required for manual mode",
            )
        try:
            segments = json.loads(manual_segments)
            if not isinstance(segments, list) or len(segments) == 0:
                raise ValueError
            for seg in segments:
                if "start" not in seg or "end" not in seg:
                    raise ValueError
                if float(seg["end"]) <= float(seg["start"]):
                    raise ValueError
            # Ranges sharing a group are stitched into one clip, so overlapping
            # members would play the same footage twice.
            by_group: dict[str, list[tuple[float, float]]] = {}
            for seg in segments:
                group = seg.get("group")
                if group is None:
                    continue
                by_group.setdefault(group, []).append(
                    (float(seg["start"]), float(seg["end"]))
                )
            for group, members in by_group.items():
                ordered = sorted(members)
                for a, b in zip(ordered, ordered[1:]):
                    if b[0] < a[1]:
                        raise HTTPException(
                            status_code=400,
                            detail=f"ranges in group '{group}' overlap",
                        )
        except HTTPException:
            raise
        except (json.JSONDecodeError, ValueError, TypeError):
            raise HTTPException(
                status_code=400,
                detail="manual_segments must be a JSON array of {start, end} objects with end > start",
            )

    # Validate user_prompt length
    if user_prompt and len(user_prompt) > 2000:
        raise HTTPException(
            status_code=400,
            detail="user_prompt must be 2000 characters or fewer",
        )

    # Validate and normalize platforms
    valid_platforms = {"instagram", "youtube", "tiktok", "universal"}
    if platforms:
        platform_list = [p.strip() for p in platforms.split(",") if p.strip()]
        invalid = set(platform_list) - valid_platforms
        if invalid:
            raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
        if not platform_list:
            raise HTTPException(status_code=400, detail="At least one platform is required")
        platforms = ",".join(platform_list)
    else:
        platforms = "instagram,youtube,tiktok"

    # Validate optional JSON configs
    if caption_style:
        try:
            json.loads(caption_style)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="caption_style must be valid JSON")
    if audio_config:
        try:
            cfg = json.loads(audio_config)
            if "audio_track_id" not in cfg:
                raise ValueError
        except (json.JSONDecodeError, TypeError, ValueError):
            raise HTTPException(status_code=400, detail="audio_config must be valid JSON with audio_track_id")
    if overlay_config:
        try:
            json.loads(overlay_config)
        except (json.JSONDecodeError, TypeError):
            raise HTTPException(status_code=400, detail="overlay_config must be valid JSON")

    # Validate story mode config
    if mode == "story":
        if story_config:
            try:
                sc = json.loads(story_config)
            except (json.JSONDecodeError, TypeError):
                raise HTTPException(status_code=400, detail="story_config must be valid JSON")
            sc_min = sc.get("min_duration", 60)
            sc_max = sc.get("max_duration", 180)
            if not (30 <= sc_min <= 300):
                raise HTTPException(status_code=400, detail="story_config min_duration must be between 30 and 300")
            if not (60 <= sc_max <= 600):
                raise HTTPException(status_code=400, detail="story_config max_duration must be between 60 and 600")
            if sc_min >= sc_max:
                raise HTTPException(status_code=400, detail="story_config min_duration must be less than max_duration")
        else:
            story_config = json.dumps({"min_duration": 60, "max_duration": 180})

    # Validate title_prefix length
    if title_prefix and len(title_prefix) > 200:
        raise HTTPException(status_code=400, detail="title_prefix must be 200 characters or fewer")

    if analysis_model_id is not None:
        try:
            analysis_model.require_offerable(analysis_model_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    if caption_language_id is not None:
        try:
            caption_language.require_offerable(caption_language_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Validate project access (owner or tenant member with write)
    if not await can_write_project(db, project_id, user):
        raise HTTPException(status_code=400, detail="Project not found")

    # Handle prompt version (for AI, scene, and story modes)
    prompt_version_id = None
    if mode in ("ai", "scene", "story") and system_prompt is not None:
        if mode == "story":
            # Story length lives in story_config; the prompt-version range is
            # the AI/scene clip range, and a story run has no say in it. Taking
            # the submitted values here is how a story job used to write 60-180
            # into the project's prompt history, which is what pre-fills the
            # AI-mode duration boxes.
            min_dur, max_dur = 30, 60
        else:
            min_dur = min_clip_duration or 30
            max_dur = max_clip_duration or 60
        if min_dur >= max_dur:
            raise HTTPException(
                status_code=400,
                detail="min_clip_duration must be less than max_clip_duration",
            )

        # Check if an identical prompt version already exists
        existing_pv_result = await db.execute(
            select(PromptVersion).where(
                PromptVersion.project_id == project_id,
                PromptVersion.system_prompt == system_prompt,
                PromptVersion.user_prompt == (user_prompt or None),
                PromptVersion.min_clip_duration == min_dur,
                PromptVersion.max_clip_duration == max_dur,
            ).order_by(PromptVersion.version.desc()).limit(1)
        )
        existing_pv = existing_pv_result.scalar_one_or_none()

        if existing_pv:
            # Reuse existing prompt version
            prompt_version_id = existing_pv.id
        else:
            # Create a new prompt version only if it doesn't exist
            from sqlalchemy import func as sa_func
            result = await db.execute(
                select(sa_func.coalesce(sa_func.max(PromptVersion.version), 0)).where(
                    PromptVersion.project_id == project_id
                )
            )
            current_max = result.scalar()

            pv = PromptVersion(
                project_id=project_id,
                user_id=user.id,
                version=current_max + 1,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                min_clip_duration=min_dur,
                max_clip_duration=max_dur,
            )
            db.add(pv)
            await db.flush()
            prompt_version_id = pv.id

    job_id = str(uuid.uuid4())
    job_dir = settings.data_dir / "jobs" / job_id

    if youtube_url:
        source_type = "youtube"
        source_url = youtube_url
        source_filename = None
        source_key = source_key_for_url(youtube_url)
        source = youtube_url

        # Naming a re-submission of a URL already seen.
        if not title:
            is_prior_submission = (JobRecord.source_url == youtube_url) & (
                JobRecord.user_id == user.id
            )
            copy_count = (
                await db.execute(
                    select(func.count())
                    .select_from(JobRecord)
                    .where(is_prior_submission)
                )
            ).scalar_one()

            if copy_count:
                # Build from the ORIGINAL job, not the most recent one. Taking
                # the newest would wrap the previous copy's name, so every
                # re-submission would grow the title by another marker.
                original_title = (
                    await db.execute(
                        select(JobRecord.title)
                        .where(is_prior_submission)
                        .order_by(JobRecord.created_at.asc())
                        .limit(1)
                    )
                ).scalar_one_or_none()

                # A YouTube job has no title until the download stage reads it
                # from the video. If the original is still unnamed there is
                # nothing to copy, so leave this job unnamed too and let the
                # pipeline name it the way it names a first submission.
                if original_title:
                    base_title = _strip_copy_marker(original_title)
                    marker = "Copy" if copy_count == 1 else f"Copy {copy_count}"
                    # The marker goes in front of the whole name, prefix
                    # included, so the prefix must not be applied again below.
                    # The raw video title is not stored on its own, so the
                    # original's name is the only base available: a copy keeps
                    # the prefix baked into it and drops this request's own.
                    title = f"{marker} - {base_title}"
                    title_prefix = None
    elif upload_id:
        # The bytes are already here; this is where they become a job. Nothing
        # is created until the claim succeeds, so a refusal below leaves the
        # upload intact and resumable rather than making somebody send a
        # gigabyte again to fix a form field.
        source_type = "upload"
        source_url = None
        try:
            claimed = await upload_session.claim_for_job(db, upload_id, user_id=user.id)
        except LookupError as missing:
            raise HTTPException(status_code=400, detail=str(missing))
        except upload_session.UploadRefused as refusal:
            raise HTTPException(status_code=400, detail=str(refusal))

        source_filename = claimed.filename
        source_key = claimed.source_key
        video_path = job_dir / "source.mp4"
        source = str(video_path)
        # The bytes stay staged until this job is committed, below. Moving them
        # now would survive a rollback that put the session row back, leaving
        # an upload that says it is resumable and has nothing behind it.
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    if not title and source_type == "upload":
        title = source_filename

    # Prepend title prefix to explicit title
    if title_prefix and title:
        title = f"{title_prefix} {title}"

    job = await create_job(
        db,
        job_id=job_id,
        user_id=user.id,
        source_type=source_type,
        project_id=project_id,
        source_url=source_url,
        source_filename=source_filename,
        source_key=source_key,
        title=title,
        platforms=platforms,
        mode=mode,
        prompt_version_id=prompt_version_id,
        manual_segments=manual_segments if mode == "manual" else None,
        user_prompt=user_prompt if mode in ("ai", "scene", "story") else None,
        analysis_model=analysis_model_id,
        caption_language=caption_language_id,
        caption_style=caption_style,
        audio_config=audio_config,
        overlay_config=overlay_config,
        story_config=story_config if mode == "story" else None,
        title_prefix=title_prefix,
        force_transcribe=force_transcribe,
    )
    await db.commit()

    if source_type == "upload":
        # Keyed on the source this job actually took, not on a form field: the
        # two agree today only because a request naming both is refused above,
        # and this block reaching for a `claimed` the branch never set would be
        # a 500 *after* the commit, leaving a job nothing ever runs.
        #
        # Durable now, so the bytes can move to where the pipeline looks for
        # them - and the store gets its copy once they are there.
        #
        # Anything failing here is past the point of no return: the job row is
        # committed and its upload is gone, so there is nothing to roll back
        # to. Say so on the job rather than leaving it sitting at 0% with no
        # error and no run behind it - `fail_stranded_jobs` would only rescue
        # it at the next restart, which on a long-lived process is never.
        try:
            await upload_session.place_source(claimed.staged_path, video_path)
            await upload_in_thread(
                get_storage_backend(), video_path, storage_keys.job_source(job_id)
            )
        except Exception as failed:
            logger.exception("Could not place the source video for job %s", job_id)
            await update_job(
                db,
                job_id,
                status="failed",
                error="The uploaded video could not be stored. Please upload it again.",
                finished_at=datetime.now(timezone.utc),
            )
            await db.commit()
            raise HTTPException(
                status_code=500, detail="The uploaded video could not be stored"
            ) from failed

    from app.services.pipeline import run_pipeline
    _launch(run_pipeline(job.id, source, deps=_pipeline_deps(session_maker)))

    return {"job_id": job.id, "status": job.status}


@router.post("/jobs/assign-orphans")
async def assign_orphan_jobs(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    project_id = body.get("project_id")
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")

    if not await can_write_project(db, project_id, user):
        raise HTTPException(status_code=400, detail="Project not found")

    # Find all jobs without a project for this user
    result = await db.execute(
        select(JobRecord).where(
            JobRecord.user_id == user.id,
            JobRecord.project_id.is_(None),
        )
    )
    orphans = result.scalars().all()
    for job in orphans:
        job.project_id = project_id
    await db.commit()

    return {"assigned": len(orphans)}


@router.post("/jobs/{job_id}/retry")
async def retry_job_endpoint(
    job_id: str,
    body: dict | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    """Re-run this job, optionally on a different analysis model.

    Re-running a job in place is one behaviour, and which recipe it re-runs
    with is a parameter of it. A second route would have to repeat the claim
    below, whose correctness depends on where it sits. See ADR 0009.
    """
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Allow retrying any job except queued/running
    if job.status == "queued":
        raise HTTPException(status_code=400, detail="Job is already queued")

    chosen_model = (body or {}).get("analysis_model")
    if chosen_model is not None:
        try:
            analysis_model.require_offerable(chosen_model)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    elif job.analysis_model is not None:
        # Nothing chosen, so this re-runs the recipe the job recorded - which
        # it cannot do if that model has since been withdrawn. Say so, rather
        # than substituting: a different model picks different clips, and a
        # silent swap leaves somebody unable to explain the change.
        try:
            analysis_model.require_offerable(job.analysis_model)
        except ValueError as e:
            raise HTTPException(
                status_code=400,
                detail=f"{e}. Choose a different model to re-run this job.",
            )

    retryable_statuses = ("complete", "failed", "cancelled", "downloading", "waiting_for_gpu",
                          "transcribing", "analyzing",
                          "extracting", "cropping", "captioning", "exporting")
    if job.status not in retryable_statuses:
        raise HTTPException(status_code=400, detail=f"Cannot retry job with status: {job.status}")

    # A live status can mean two very different things: a run that is genuinely
    # working, or one stranded by a restart with nothing behind it. Retry exists
    # to rescue the second, so the status alone cannot decide - but starting a
    # second pipeline on a job that really is running leaves two runs writing
    # the same job, transcript, clips and exports.
    #
    # Claim the job here, before the first await. Everything below yields to the
    # event loop, so a check that only looked would let a second retry arriving
    # in that window pass too.
    #
    # Cancelling marks the row straight away but the run only notices between
    # stages, so a job can read as cancelled while its pipeline is still
    # writing. Telling that user to cancel would send them round in a circle,
    # so say which of the two this is.
    if not claim_pipeline(job_id):
        if is_cancel_pending(job_id):
            detail = (
                "This job is still stopping after you cancelled it. "
                "You can retry it once it has stopped."
            )
        else:
            detail = "This job is still running. Cancel it before retrying."
        raise HTTPException(status_code=409, detail=detail)

    try:
        # Clear old clips from DB
        await clear_clips(db, job_id)

        # Reset job state and timestamps
        fields = dict(
            status="queued",
            error=None,
            progress_percent=0,
            progress_message="",
            started_at=None,
            finished_at=None,
        )
        if chosen_model is not None:
            # Through the same rule every other write path uses. This is a
            # write like any other, and the mode decides what may be recorded:
            # filing a model against a job that never runs the analyzer would
            # make its page claim it had been analysed, and would make the job
            # refuse to retry at all once that model was withdrawn.
            fields["analysis_model"] = analysis_model.to_record(job.mode, chosen_model)
        await update_job(db, job_id, **fields)

        # Everything that can fail happens before the job is committed as
        # queued. Committing first would leave a job sitting at queued with no
        # pipeline behind it if the cleanup or the launch then raised - stuck
        # in exactly the state this change set out to make recoverable.
        clips_dir = settings.data_dir / "jobs" / job_id / "clips"
        if clips_dir.exists():
            await rmtree_in_thread(clips_dir)
            clips_dir.mkdir()
        await delete_prefix_in_thread(
            get_storage_backend(), storage_keys.job_clips_prefix(job_id)
        )

        # Reconstruct source
        if job.source_type == "youtube":
            source = job.source_url
        else:
            source = str(settings.data_dir / "jobs" / job_id / "source.mp4")

        await db.commit()

        from app.services.pipeline import run_pipeline
        _launch(run_pipeline(job_id, source, deps=_pipeline_deps(session_maker)))
    except BaseException:
        # The run never started, so nothing will release the claim. Leaving it
        # would make a failed retry permanently unretryable.
        release_pipeline(job_id)
        raise

    return {"job_id": job_id, "status": "queued"}


@router.get("/jobs/{job_id}/prompt-details")
async def get_job_prompt_details(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get full prompt details for editing."""
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Return prompt version details if available
    if job.prompt_version:
        return {
            "system_prompt": job.prompt_version.system_prompt,
            "user_prompt": job.prompt_version.user_prompt,
            "min_clip_duration": job.prompt_version.min_clip_duration,
            "max_clip_duration": job.prompt_version.max_clip_duration,
            "version": job.prompt_version.version,
        }

    # Fallback to defaults for jobs without prompt version
    from app.services.analyzer import DEFAULT_SYSTEM_PROMPT
    return {
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "user_prompt": None,
        "min_clip_duration": 30,
        "max_clip_duration": 60,
        "version": None,
    }


@router.post("/jobs/{job_id}/retry-with-prompt")
async def retry_job_with_prompt(
    job_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    """Create a new job with a new prompt version."""
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Only allow retrying completed/failed/cancelled jobs
    if job.status not in ("complete", "failed", "cancelled"):
        raise HTTPException(
            status_code=400,
            detail="Can only retry completed, failed, or cancelled jobs",
        )

    # Extract and validate prompt data
    system_prompt = body.get("system_prompt")
    user_prompt = body.get("user_prompt")
    if job.mode == "story":
        # A story retry keeps the original job's story_config, which is where
        # story length lives; the submitted range is the prompt editor echoing
        # numbers back. Saving it would write story durations into the
        # project's prompt history, which pre-fills the AI-mode duration boxes.
        min_clip_duration, max_clip_duration = 30, 60
    else:
        min_clip_duration = body.get("min_clip_duration", 30)
        max_clip_duration = body.get("max_clip_duration", 60)
    title_override = body.get("title")
    # Retrying is where somebody lands after reading a transcript they do not
    # believe, so this is one of the two places the escape hatch is offered.
    # Taken only as a real JSON boolean: this body is untyped, and coercing
    # would read the string "false" as true, which is the opposite of what the
    # caller asked for and costs them a whole transcription.
    # Asked for on this retry rather than inherited, the same as
    # force_transcribe below: this panel's form shows what the new run will
    # use, so the answer belongs to the form. Left out, the job being retried
    # keeps its model, which is what somebody rewording a prompt expects.
    chosen_model = body.get("analysis_model") or job.analysis_model
    if chosen_model is not None:
        try:
            analysis_model.require_offerable(chosen_model)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    force_transcribe = body.get("force_transcribe", False)
    if not isinstance(force_transcribe, bool):
        raise HTTPException(
            status_code=400, detail="force_transcribe must be true or false"
        )

    if not system_prompt:
        raise HTTPException(status_code=400, detail="system_prompt is required")

    if user_prompt and len(user_prompt) > 2000:
        raise HTTPException(
            status_code=400,
            detail="user_prompt must be 2000 characters or fewer",
        )

    # Validate durations
    if not (5 <= min_clip_duration <= 300):
        raise HTTPException(
            status_code=400,
            detail="min_clip_duration must be between 5 and 300 seconds",
        )
    if not (10 <= max_clip_duration <= 600):
        raise HTTPException(
            status_code=400,
            detail="max_clip_duration must be between 10 and 600 seconds",
        )
    if min_clip_duration >= max_clip_duration:
        raise HTTPException(
            status_code=400,
            detail="min_clip_duration must be less than max_clip_duration",
        )

    # Check if job has a project
    if not job.project_id:
        raise HTTPException(
            status_code=400,
            detail="Job must belong to a project to create prompt versions",
        )

    # Create or reuse prompt version (same deduplication logic as job creation)
    existing_pv_result = await db.execute(
        select(PromptVersion).where(
            PromptVersion.project_id == job.project_id,
            PromptVersion.system_prompt == system_prompt,
            PromptVersion.user_prompt == (user_prompt or None),
            PromptVersion.min_clip_duration == min_clip_duration,
            PromptVersion.max_clip_duration == max_clip_duration,
        ).order_by(PromptVersion.version.desc()).limit(1)
    )
    existing_pv = existing_pv_result.scalar_one_or_none()

    if existing_pv:
        prompt_version_id = existing_pv.id
        new_version = existing_pv.version
    else:
        from sqlalchemy import func as sa_func
        result = await db.execute(
            select(sa_func.coalesce(sa_func.max(PromptVersion.version), 0)).where(
                PromptVersion.project_id == job.project_id
            )
        )
        current_max = result.scalar()

        pv = PromptVersion(
            project_id=job.project_id,
            user_id=user.id,
            version=current_max + 1,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            min_clip_duration=min_clip_duration,
            max_clip_duration=max_clip_duration,
        )
        db.add(pv)
        await db.flush()
        prompt_version_id = pv.id
        new_version = pv.version

    # Supplying a prompt is asking for the video to be analysed, and this route
    # already drops the manual segments a manual job was built from. Left in
    # manual mode the new job would have nothing manual about it, the
    # pipeline's dispatch would fall through to the AI path anyway, and the
    # mode would still say it records no model - handing the stage that
    # requires one a job that has none. Say what it now is instead.
    new_mode = job.mode if job.mode in analysis_model.ANALYSING_MODES else "ai"

    # Generate new job ID and title
    new_job_id = str(uuid.uuid4())
    new_title = title_override or generate_version_title(job.title, new_version)

    # Create job directory
    job_dir = settings.data_dir / "jobs" / new_job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    # Reconstruct source
    if job.source_type == "youtube":
        source = job.source_url
    else:
        # An upload has no URL to fetch from again, so the bytes have to be
        # carried across to the new job. The pipeline's download stage does
        # nothing for a non-URL source, and every later stage reads the new
        # job's own directory, so without this copy the retry starts with no
        # video at all.
        #
        # A source video can be gigabytes, so the fetch, the copy and the
        # re-upload all go off the event loop. Done inline they would hold it
        # for the whole of each, stalling every other request and every live
        # progress stream while one retry moved its bytes around.
        original_path = settings.data_dir / "jobs" / job_id / "source.mp4"
        if not original_path.exists():
            # Only worth a fetch when the local copy is gone. In local mode
            # download is a no-op, so a missing file here means missing for
            # good; in s3 mode this pulls it back.
            await download_in_thread(
                get_storage_backend(),
                storage_keys.job_source(job_id),
                original_path,
            )
        if not original_path.exists():
            raise HTTPException(
                status_code=400,
                detail="Source video no longer available",
            )
        source_path = job_dir / "source.mp4"
        await copy_in_thread(original_path, source_path)
        await upload_in_thread(
            get_storage_backend(),
            source_path,
            storage_keys.job_source(new_job_id),
        )
        source = str(source_path)

    # Create new job with copied fields
    new_job = await create_job(
        db,
        job_id=new_job_id,
        user_id=user.id,
        source_type=job.source_type,
        project_id=job.project_id,
        source_url=job.source_url,
        source_filename=job.source_filename,
        # Same video, so the same key - inherited rather than recomputed,
        # because for an upload the bytes are the only evidence and re-reading
        # them would mean another pass over gigabytes. A job made before keys
        # were recorded has none to inherit; when its source is a link the key
        # is still there for the reading, so this run picks one up.
        source_key=job.source_key or source_key_for_url(job.source_url),
        title=new_title,
        platforms=job.platforms,
        mode=new_mode,
        prompt_version_id=prompt_version_id,
        manual_segments=None,  # Don't copy manual segments for prompt editing
        user_prompt=user_prompt,
        caption_style=job.caption_style,
        caption_language=job.caption_language,
        audio_config=job.audio_config,
        overlay_config=job.overlay_config,
        story_config=getattr(job, "story_config", None),
        title_prefix=getattr(job, "title_prefix", None),
        # Asked for on this retry, not inherited: the run being retried may
        # have forced already, and repeating that silently would re-transcribe
        # a video whose transcript is now the corrected one.
        force_transcribe=force_transcribe,
        analysis_model=chosen_model,
    )
    await db.commit()

    # Start pipeline
    from app.services.pipeline import run_pipeline
    _launch(run_pipeline(new_job_id, source, deps=_pipeline_deps(session_maker)))

    return {
        "job_id": new_job.id,
        "status": new_job.status,
        "title": new_job.title,
        "prompt_version": {
            "id": prompt_version_id,
            "version": new_version,
            "min_clip_duration": min_clip_duration,
            "max_clip_duration": max_clip_duration,
        },
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status in ("complete", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail="Job is not running")

    request_cancel(job_id)
    await update_job(db, job_id, status="cancelled", error="Cancelled by user")
    await db.commit()

    return {"job_id": job_id, "status": "cancelled"}


@router.patch("/jobs/{job_id}")
async def update_job_endpoint(
    job_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    if "project_id" in body:
        project_id = body["project_id"]
        if not await can_write_project(db, project_id, user):
            raise HTTPException(status_code=400, detail="Project not found")
        await update_job(db, job_id, project_id=project_id)

    if "title" in body:
        await update_job(db, job_id, title=body["title"])

    await db.commit()
    job = await get_job(db, job_id)
    return JobOut.from_record(job)


@router.delete("/jobs/{job_id}")
async def delete_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in ("complete", "failed", "cancelled"):
        raise HTTPException(status_code=400, detail="Cannot delete a running job")

    await db.delete(job)
    await db.commit()

    # Clean up files on disk and R2
    job_dir = settings.data_dir / "jobs" / job_id
    await rmtree_in_thread(job_dir)
    await delete_prefix_in_thread(get_storage_backend(), storage_keys.job_prefix(job_id))

    return {"ok": True}


@router.get("/jobs/{job_id}")
async def get_job_endpoint(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")
    return JobOut.from_record(job)


@router.get("/jobs/{job_id}/events")
async def job_events(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    queue = event_bus.subscribe(job_id)

    async def event_generator():
        try:
            while True:
                msg = await queue.get()
                yield {
                    "event": msg["event"],
                    "data": json.dumps(msg["data"]),
                }
                if msg["event"] in ("complete", "error"):
                    break
        finally:
            event_bus.unsubscribe(job_id, queue)

    return EventSourceResponse(event_generator())


@router.get("/jobs/{job_id}/transcript")
async def get_transcript(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    await download_in_thread(
        get_storage_backend(),
        storage_keys.job_transcript(job_id),
        transcript_path,
    )
    if not transcript_path.exists():
        raise HTTPException(status_code=404, detail="Transcript not available")

    return json.loads(transcript_path.read_text())


@router.patch("/jobs/{job_id}/transcript")
async def update_transcript(
    job_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    if not transcript_path.exists():
        raise HTTPException(status_code=404, detail="Transcript not available")

    segments = body.get("segments")
    if not segments or not isinstance(segments, list):
        raise HTTPException(status_code=400, detail="segments must be a non-empty list")

    # Validate each segment has required fields
    for seg in segments:
        if "start" not in seg or "end" not in seg or "text" not in seg:
            raise HTTPException(
                status_code=400,
                detail="Each segment must have start, end, and text fields",
            )

    # Read existing transcript and update segments
    transcript_data = json.loads(transcript_path.read_text())
    transcript_data["segments"] = segments
    transcript_path.write_text(json.dumps(transcript_data, indent=2))
    await upload_in_thread(
        get_storage_backend(),
        transcript_path,
        storage_keys.job_transcript(job_id),
    )

    return {"ok": True, "segments": len(segments)}


@router.get("/jobs/{job_id}/scenes")
async def get_scenes(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get detected scenes for a job."""
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    if not job.scene_data:
        raise HTTPException(status_code=404, detail="Scene data not available")

    scenes = json.loads(job.scene_data)
    thumbnail_urls = []
    for i, scene in enumerate(scenes):
        thumb_path = settings.data_dir / "jobs" / job_id / "scenes" / f"scene_{i:03d}.jpg"
        if thumb_path.exists():
            scene["thumbnail_url"] = f"/api/clips/{job_id}/scenes/scene_{i:03d}.jpg"
        else:
            scene["thumbnail_url"] = None
        thumbnail_urls.append(scene)

    return {"scenes": thumbnail_urls}


@router.post("/jobs/{job_id}/detect-scenes")
async def detect_scenes_endpoint(
    job_id: str,
    body: dict = Body(default={}),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Run scene detection on a job's source video."""
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    method = body.get("method", "adaptive")
    if method not in ("adaptive", "content"):
        raise HTTPException(status_code=400, detail="method must be 'adaptive' or 'content'")

    video_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    await download_in_thread(get_storage_backend(), storage_keys.job_source(job_id), video_path)
    if not video_path.exists():
        raise HTTPException(status_code=400, detail="Source video not found")


    threshold = body.get("threshold")
    min_scene_len = body.get("min_scene_len", 15)

    from app.services.scene_detector import detect_scenes, extract_scene_thumbnail
    from app.worker import run_in_thread

    scenes = await run_in_thread(
        detect_scenes, video_path, method, threshold, min_scene_len
    )

    # Load transcript if available to add descriptions
    from app.models import Transcript
    transcript = None
    if job.transcript_json:
        transcript = Transcript.model_validate_json(job.transcript_json)

    # Generate thumbnails and add descriptions for each scene
    scenes_dir = settings.data_dir / "jobs" / job_id / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    for i, scene in enumerate(scenes):
        # Add transcript excerpt as description
        if transcript:
            excerpt = ""
            for seg in transcript.segments:
                if seg.end > scene["start_time"] and seg.start < scene["end_time"]:
                    excerpt += seg.text.strip() + " "
            scene["description"] = excerpt.strip()[:200]  # Limit to 200 chars
        else:
            scene["description"] = ""

        # Generate thumbnail
        thumb_path = scenes_dir / f"scene_{i:03d}.jpg"
        mid_time = (scene["start_time"] + scene["end_time"]) / 2
        try:
            await run_in_thread(
                extract_scene_thumbnail, video_path, mid_time, thumb_path
            )
            await upload_in_thread(
                get_storage_backend(),
                thumb_path,
                storage_keys.job_scene_thumb(job_id, i),
            )
        except Exception:
            pass  # Thumbnail generation is best-effort

    # Store scene data on the job
    await update_job(db, job_id, scene_data=json.dumps(scenes))
    await db.commit()

    return {"scenes": scenes, "total": len(scenes)}


@router.post("/video-preview")
async def video_preview(
    body: dict = Body(...),
    user: User = Depends(require_approved),
):
    url = body.get("url")
    if not url:
        raise HTTPException(status_code=400, detail="url is required")

    from app.services.downloader import validate_url
    try:
        validate_url(url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    from app.services.downloader import get_video_metadata
    from app.worker import run_in_thread
    try:
        metadata = await run_in_thread(get_video_metadata, url)
        return metadata
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/jobs/{job_id}/translate")
async def translate_job(
    job_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    target_language = body.get("target_language")
    if not target_language:
        raise HTTPException(status_code=400, detail="target_language is required")

    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    if not transcript_path.exists():
        raise HTTPException(status_code=404, detail="Transcript not available")

    from app.models import Transcript
    from app.services.translator import translate_transcript
    from app.worker import run_in_thread

    transcript = Transcript.model_validate_json(transcript_path.read_text())
    translated = await run_in_thread(translate_transcript, transcript, target_language)

    # Save translated transcript
    translated_path = settings.data_dir / "jobs" / job_id / f"transcript_{target_language.lower()}.json"
    translated_path.write_text(translated.model_dump_json(indent=2))
    await upload_in_thread(
        get_storage_backend(),
        translated_path,
        storage_keys.job_translated_transcript(job_id, target_language),
    )

    return {"language": target_language, "segments": len(translated.segments)}


@router.post("/jobs/batch")
async def batch_create_jobs(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    project_id = body.get("project_id")
    urls = body.get("urls", [])
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")
    if not urls or not isinstance(urls, list):
        raise HTTPException(status_code=400, detail="urls must be a non-empty list")

    from app.services.downloader import validate_url
    for url in urls:
        try:
            validate_url(url)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    if not await can_write_project(db, project_id, user):
        raise HTTPException(status_code=400, detail="Project not found")

    job_ids = []
    for url in urls:
        job_id = str(uuid.uuid4())
        job_dir = settings.data_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "clips").mkdir(exist_ok=True)

        await create_job(
            db,
            job_id=job_id,
            user_id=user.id,
            source_type="youtube",
            project_id=project_id,
            source_url=url,
            source_key=source_key_for_url(url),
        )
        job_ids.append(job_id)

    await db.commit()

    from app.services.pipeline import run_pipeline
    for job_id, url in zip(job_ids, urls):
        _launch(run_pipeline(job_id, url, deps=_pipeline_deps(session_maker)))

    return {"job_ids": job_ids}


@router.post("/jobs/ab-test")
async def ab_test_create(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    source = body.get("source")
    prompt_version_ids = body.get("prompt_version_ids", [])
    project_id = body.get("project_id")

    if not source:
        raise HTTPException(status_code=400, detail="source is required")

    from app.services.downloader import validate_url
    try:
        validate_url(source)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if not prompt_version_ids or len(prompt_version_ids) < 2:
        raise HTTPException(status_code=400, detail="At least 2 prompt_version_ids required")
    if not project_id:
        raise HTTPException(status_code=400, detail="project_id is required")

    if not await can_write_project(db, project_id, user):
        raise HTTPException(status_code=400, detail="Project not found")

    job_ids = []
    for pv_id in prompt_version_ids:
        # Validate prompt version exists
        pv_result = await db.execute(
            select(PromptVersion).where(PromptVersion.id == pv_id)
        )
        if not pv_result.scalar_one_or_none():
            raise HTTPException(status_code=400, detail=f"Prompt version {pv_id} not found")

        job_id = str(uuid.uuid4())
        job_dir = settings.data_dir / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "clips").mkdir(exist_ok=True)

        await create_job(
            db,
            job_id=job_id,
            user_id=user.id,
            source_type="youtube",
            project_id=project_id,
            source_url=source,
            source_key=source_key_for_url(source),
            prompt_version_id=pv_id,
        )
        job_ids.append(job_id)

    await db.commit()

    from app.services.pipeline import run_pipeline
    for job_id in job_ids:
        _launch(run_pipeline(job_id, source, deps=_pipeline_deps(session_maker)))

    return {"job_ids": job_ids}


@router.get("/jobs")
async def list_jobs(
    project_id: str | None = None,
    tag: str | None = None,
    status: str | None = None,
    page: int = 1,
    per_page: int = 20,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    jobs, total = await list_user_jobs(
        db,
        user_id=user.id,
        project_id=project_id,
        tag_id=tag,
        status=status,
        page=page,
        per_page=per_page,
        active_tenant_id=user.active_tenant_id,
    )
    return {
        "jobs": [JobOut.from_record(j) for j in jobs],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


@router.post("/jobs/{job_id}/share")
async def share_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id:
        raise HTTPException(status_code=403, detail="Only the job owner can share")
    if not job.project_id:
        raise HTTPException(status_code=400, detail="Job must belong to a project")

    project = await db.get(Project, job.project_id)
    if not project or not project.tenant_id:
        raise HTTPException(status_code=400, detail="Project is not in a tenant")

    job.shared_with_tenant = True
    await db.commit()
    return {"shared_with_tenant": True}


@router.post("/jobs/{job_id}/unshare")
async def unshare_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id != user.id:
        raise HTTPException(status_code=403, detail="Only the job owner can unshare")

    job.shared_with_tenant = False
    await db.commit()
    return {"shared_with_tenant": False}
