import asyncio
import io
import json
import logging
import math
import os
import re
import subprocess
import uuid
import weakref
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_access_job, can_access_jobs, can_write_project, require_approved
from app.config import settings
from app.database import get_db, get_session_maker
from app.clip_repository import (
    add_clip,
    delete_clips,
    get_clip,
    get_clips,
    max_clip_index,
    update_clip,
    upsert_clip_export,
)
from app.db_models import ClipRecord, User
from app.job_repository import create_job, get_job, get_job_access, update_job
from app.models import ClipOut, Word
from app.services import captioner, exporter, merger, subtitle_generator
from app.services import http_cache, json_io, storage_keys, zip_stream
from app.services.clip_renderer import (
    RenderRequest,
    default_render_deps,
    export_video,
    render_clip,
)
from app.services.ffmpeg_utils import write_frame_thumbnail
from app.services.storage import (
    copy_in_thread,
    delete_in_thread,
    delete_prefixes_in_thread,
    download_in_thread,
    get_storage_backend,
    have_object_in_thread,
    media_type_for,
    stream_in_thread,
    unlink_prefixed_in_thread,
    upload_in_thread,
)
from app.worker import run_in_thread

router = APIRouter()
logger = logging.getLogger(__name__)

# How many clips one batched version listing may name, and how many of their
# documents it reads at once. The cap is a bound on the work one request can
# ask for; the concurrency is a bound on how many store connections a page of
# clips opens at the same moment.
MAX_VERSION_BATCH = 200
VERSION_BATCH_CONCURRENCY = 8

# How many clip posters may be cut at the same time. Every other fan-out in this
# app is bounded inside one request; this one is bounded across requests,
# because the fan-out is the page: a job page of twenty clips rendered before
# posters existed asks for twenty of them in the same instant, and a poster that
# has to be cut may first have to fetch a whole clip video back from the store.
# The ffmpeg call itself is already bounded by the CPU pool's four slots - this
# bounds the fetching that goes with it.
POSTER_CUT_CONCURRENCY = 4

# One semaphore per event loop rather than one for the process: an
# ``asyncio.Semaphore`` binds itself to the first loop that awaits it and raises
# on any other, and the test suite runs a loop per test. A loop that has gone
# takes its entry with it.
_poster_slots_by_loop: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _poster_cut_slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slots = _poster_slots_by_loop.get(loop)
    if slots is None:
        slots = asyncio.Semaphore(POSTER_CUT_CONCURRENCY)
        _poster_slots_by_loop[loop] = slots
    return slots


# Version metadata helper functions
def _get_version_metadata_path(job_id: str, clip_name: str) -> Path:
    """Get path to version metadata file."""
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    return clips_dir / f"{clip_name}_versions.json"


async def _load_version_metadata(job_id: str, clip_name: str) -> dict:
    """Load version metadata, return empty structure if doesn't exist."""
    path = _get_version_metadata_path(job_id, clip_name)
    await download_in_thread(
        get_storage_backend(),
        storage_keys.clip_versions(job_id, clip_name),
        path,
    )

    metadata = await json_io.read_json(path)
    if metadata is not None:
        return metadata

    # Default structure
    return {
        "versions": [],
        "active_version": None
    }


async def _save_version_metadata(job_id: str, clip_name: str, metadata: dict):
    """Save version metadata to file and R2."""
    path = _get_version_metadata_path(job_id, clip_name)
    await json_io.write_json(path, metadata)
    await upload_in_thread(
        get_storage_backend(),
        path,
        storage_keys.clip_versions(job_id, clip_name),
    )


def _clip_own_renders(clip) -> set[str]:
    """The file names a clip's own render wrote.

    Three files belong to the clip rather than to any version of it: the edit
    base (its whole video, uncaptioned), the body (captioned, undecorated) and
    the preview (what `preview_url` points at). Everything a saved version
    writes carries that version's name, so this set is exactly the names a
    version may reference but must never remove.
    """
    name = clip.resolved_artifact_name
    own = {
        f"{name}_cropped.mp4",
        f"{name}_captioned.mp4",
        f"{name}_preview.mp4",
    }
    if clip.resolved_edit_base_filename:
        own.add(clip.resolved_edit_base_filename)
    return own


def _sanitize_version_name(name: str) -> str:
    """Sanitize version name for use in filenames."""
    # Remove special chars, replace spaces with underscores, lowercase
    sanitized = re.sub(r'[^\w\s-]', '', name)
    sanitized = re.sub(r'[\s]+', '_', sanitized)
    return sanitized.lower()[:50]  # Max 50 chars


async def _require_edit_base(clip, clips_dir: Path) -> Path:
    """The local file holding this clip's whole video without captions.

    Every endpoint that re-encodes a clip - burning captions into a version, or
    re-exporting it per platform - starts from this one file, and each of them
    used to name it by convention. The convention only ever held for a clip that
    is a single range, so for a clip made of several ranges it either named
    nothing or, when an earlier render of the same clip had left a file there,
    named a video of the wrong shape. Publishing that is worse than failing: it
    looks like a finished clip.

    Raises 409 when the clip does not record which file that is. The answer then
    is to re-render the clip, never to fall back to what happens to be on disk.
    """
    filename = clip.resolved_edit_base_filename
    if filename is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "This clip was rendered before its video was recorded, so there is "
                "no way to tell which file holds it. Re-render the clip, then try "
                "again."
            ),
        )
    path = clips_dir / filename
    await download_in_thread(
        get_storage_backend(),
        storage_keys.clip_cropped(clip.job_id, clip.resolved_artifact_name),
        path,
    )
    if not path.exists():
        raise HTTPException(status_code=400, detail="Cropped video not found")
    return path


@router.get("/jobs/{job_id}/clips")
async def get_job_clips(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    return {
        "clips": [
            ClipOut.from_record(c)
            for c in sorted(job.clips, key=lambda x: x.index)
        ]
    }


@router.get("/jobs/{job_id}/download")
async def batch_download_clips(
    job_id: str,
    platforms: str | None = None,
    clip_indices: str | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Parse filters
    platform_filter = None
    if platforms:
        platform_filter = set(p.strip() for p in platforms.split(",") if p.strip())

    index_filter = None
    if clip_indices:
        try:
            index_filter = set(int(i.strip()) for i in clip_indices.split(",") if i.strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="clip_indices must be comma-separated integers")

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Decide the whole contents of the archive here, while the request's DB
    # session is still open: the generator below runs as the response is sent,
    # by which time these ORM relationships can no longer be walked.
    wanted: list[tuple[str, Path, str]] = []
    for clip in sorted(job.clips, key=lambda x: x.index):
        if index_filter is not None and clip.index not in index_filter:
            continue

        # Sanitize clip title for filename
        safe_title = re.sub(r'[^\w\s-]', '', clip.title)[:50].strip() or f"clip_{clip.index}"

        for export in clip.exports:
            if platform_filter and export.platform not in platform_filter:
                continue

            wanted.append((
                storage_keys.clip_export(job_id, export.filename),
                clips_dir / export.filename,
                f"{safe_title}_{export.platform}.mp4",
            ))

    async def entries():
        """Fetch each export just before it goes into the archive.

        One file is pulled back at a time rather than all of them up front, so
        the client is already receiving the first export while the second is
        still being fetched, and no more than one export is on this path's
        account at once.
        """
        for key, file_path, archive_name in wanted:
            await download_in_thread(get_storage_backend(), key, file_path)
            if file_path.exists():
                yield file_path, archive_name

    job_title = re.sub(r'[^\w\s-]', '', job.title or "clips")[:50].strip() or "clips"
    return StreamingResponse(
        zip_stream.stream_zip(entries()),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{job_title}_{job_id[:8]}.zip"'
        },
    )


async def _batch_clips(
    db: AsyncSession, clip_ids: list[str], user: User, *, missing_status: int
) -> list[ClipRecord]:
    """The clips named by ``clip_ids``, in the order asked for, refusing the
    whole batch on the first id that is unknown or not this user's to see.

    An endpoint handed a list of clips resolves them in one go: the clips
    themselves, then one access decision for the batch. Walking the list and
    asking per item costs three statements for the clip and two more for the
    check, every time round - which is what a twenty-clip delete used to pay.
    The two are indistinguishable to the caller on purpose, the same as the
    single-clip endpoints: a clip you may not see is a clip that is not there.
    """
    by_id = await get_clips(db, clip_ids)
    allowed = await can_access_jobs(db, [c.job for c in by_id.values()], user)
    clips: list[ClipRecord] = []
    for cid in clip_ids:
        clip = by_id.get(cid)
        if not clip or clip.job_id not in allowed:
            raise HTTPException(status_code=missing_status, detail=f"Clip not found: {cid}")
        clips.append(clip)
    return clips


@router.post("/clips/delete")
async def delete_clips_endpoint(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Delete one or more clips and their associated files."""
    clip_ids = body.get("clip_ids", [])
    if not isinstance(clip_ids, list) or len(clip_ids) < 1:
        raise HTTPException(status_code=400, detail="At least 1 clip_id is required")

    clip_records = await _batch_clips(db, clip_ids, user, missing_status=404)

    # Delete from database (CASCADE handles ClipExportRecord)
    await delete_clips(db, clip_records)
    await db.commit()

    # Clean up the files, one sweep per job rather than one per clip. Both
    # halves of the sweep cost a listing - a directory scan here, a paged LIST
    # over there - and every clip of a job is filed under the same clips
    # prefix, so a selection out of one job is one listing and one batched
    # delete however many clips it named. Twenty clips of a 181-object job:
    # 164.9 ms against 59.6 ms on MinIO over loopback, and 4.2 ms of directory
    # scanning against 1.7 ms, which used to be on the event loop.
    names_by_job: dict[str, list[str]] = {}
    for clip in clip_records:
        names_by_job.setdefault(clip.job_id, []).append(clip.resolved_artifact_name)

    backend = get_storage_backend()
    for job_id, clip_names in names_by_job.items():
        clips_dir = settings.data_dir / "jobs" / job_id / "clips"
        await unlink_prefixed_in_thread(clips_dir, clip_names)
        await delete_prefixes_in_thread(
            backend,
            storage_keys.job_clips_prefix(job_id),
            [storage_keys.clip_prefix(job_id, name) for name in clip_names],
        )

    return {"ok": True, "deleted": len(clip_records)}


@router.post("/clips/merge")
async def merge_clips_endpoint(
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
    session_maker=Depends(get_session_maker),
):
    clip_ids = body.get("clip_ids", [])
    if not isinstance(clip_ids, list) or len(clip_ids) < 2:
        raise HTTPException(status_code=400, detail="At least 2 clip_ids are required")

    title = body.get("title", "Merged clip")
    transition = body.get("transition", "none")
    transition_duration = body.get("transition_duration", 0.5)
    platforms = body.get("platforms", "instagram,youtube,tiktok")
    project_id = body.get("project_id")

    # Map API transition names to merger service names
    if transition not in ("none", "fade", "dissolve"):
        raise HTTPException(status_code=400, detail="transition must be 'none', 'fade', or 'dissolve'")

    # Map to merger service: none->cut, fade/dissolve->crossfade
    merger_transition = "cut" if transition == "none" else "crossfade"
    fade_duration = transition_duration if transition in ("fade", "dissolve") else 0.5

    if not isinstance(fade_duration, (int, float)) or fade_duration < 0.1 or fade_duration > 2.0:
        raise HTTPException(status_code=400, detail="fade_duration must be between 0.1 and 2.0")

    # Validate and normalize platforms
    valid_platforms = {"instagram", "youtube", "tiktok", "universal"}
    if isinstance(platforms, list):
        platforms = ",".join(platforms)
    platform_list = [p.strip() for p in platforms.split(",") if p.strip()]
    invalid = set(platform_list) - valid_platforms
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid platforms: {', '.join(invalid)}")
    if not platform_list:
        raise HTTPException(status_code=400, detail="At least one platform is required")
    platforms = ",".join(platform_list)

    # Validate project access
    if project_id:
        if not await can_write_project(db, project_id, user):
            raise HTTPException(status_code=400, detail="Project not found")

    # Validate all clips exist and user has access, collect clip file paths
    clip_records = await _batch_clips(db, clip_ids, user, missing_status=400)

    # Create a new job for the merge
    job_id = str(uuid.uuid4())
    job_dir = settings.data_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "clips").mkdir(exist_ok=True)

    job = await create_job(
        db,
        job_id=job_id,
        user_id=user.id,
        source_type="merge",
        project_id=project_id,
        title=title,
        platforms=platforms,
        mode="merge",
    )
    await db.commit()

    # Launch merge pipeline as background task
    asyncio.create_task(
        _run_merge_pipeline(
            job_id=job_id,
            clip_records=[
                (c.job_id, c.resolved_artifact_name, c.resolved_edit_base_filename)
                for c in clip_records
            ],
            transition=merger_transition,
            fade_duration=float(fade_duration),
            platforms=platform_list,
            session_maker=session_maker,
        )
    )

    return {"job_id": job_id, "status": "queued"}


async def _run_merge_pipeline(
    job_id: str,
    clip_records: list[tuple[str, str, str | None]],
    transition: str,
    fade_duration: float,
    platforms: list[str],
    *,
    session_maker=None,
):
    """Background task that runs the merge pipeline.

    Takes its session factory rather than reaching for the module-level one, so
    the task can be driven against any database - the same reason the main
    pipeline receives its collaborators instead of importing them.
    """
    from app.database import AsyncSessionLocal
    from app.event_bus import event_bus

    session_maker = session_maker or AsyncSessionLocal

    try:
        # Update job status
        async with session_maker() as db:
            await update_job(db, job_id, status="processing", progress_percent=10,
                             progress_message="Collecting source clips...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 10, "message": "Collecting source clips..."})

        # Collect clip file paths: the preview first, then the clip's own
        # uncaptioned video, then the raw extracted clip. Keys come from the
        # storage-keys builders.
        #
        # The uncaptioned video is only ever the file the clip records. There is
        # no fall back to a bare {name}_cropped.mp4 by convention: for a clip
        # made of several ranges nothing under that name belongs to this clip,
        # it is a leftover from a render of a different shape, and merging it in
        # would put the wrong footage in a finished video with no error anywhere.
        clip_paths = []
        for source_job_id, clip_name, edit_base_filename in clip_records:
            candidates = [
                (
                    f"{clip_name}_captioned.mp4",
                    storage_keys.clip_captioned(source_job_id, clip_name),
                ),
            ]
            if edit_base_filename:
                candidates.append(
                    (edit_base_filename, storage_keys.clip_cropped(source_job_id, clip_name))
                )
            candidates.append(
                (f"{clip_name}.mp4", storage_keys.clip_extracted(source_job_id, clip_name))
            )
            for filename, key in candidates:
                candidate = settings.data_dir / "jobs" / source_job_id / "clips" / filename
                await download_in_thread(get_storage_backend(), key, candidate)
                if candidate.exists():
                    clip_paths.append(candidate)
                    break
            else:
                raise FileNotFoundError(f"No clip file found for job {source_job_id} clip {clip_name}")

        # Run merge
        async with session_maker() as db:
            await update_job(db, job_id, progress_percent=30,
                             progress_message="Merging clips...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 30, "message": "Merging clips..."})

        job_dir = settings.data_dir / "jobs" / job_id
        merged_path = job_dir / "clips" / "merged.mp4"
        await run_in_thread(
            merger.merge_clips, clip_paths, merged_path, transition, fade_duration
        )
        await upload_in_thread(get_storage_backend(), merged_path, storage_keys.clip_merged(job_id))

        # Export for each platform
        async with session_maker() as db:
            await update_job(db, job_id, progress_percent=60,
                             progress_message="Exporting for platforms...")
            await db.commit()
        event_bus.publish(job_id, "progress", {"percent": 60, "message": "Exporting for platforms..."})

        # Export per platform + build export records via the shared rendering tail.
        exports_data = await export_video(
            default_render_deps(),
            job_id=job_id,
            name="merged",
            clips_dir=job_dir / "clips",
            source_video=merged_path,
            platforms=platforms,
        )

        # Calculate total duration from merged file
        total_duration = 0
        try:
            total_duration = await run_in_thread(merger._get_duration, merged_path)
        except Exception:
            pass

        # Create clip record
        async with session_maker() as db:
            await add_clip(db, job_id, {
                "index": 0,
                "artifact_name": "merged",
                "title": "Merged clip",
                "description": f"Merged from {len(clip_records)} clips",
                "start_time": 0,
                "end_time": total_duration,
                "duration": total_duration,
                "virality_score": 0,
                "reasoning": "Merged clip",
                "preview_url": "",
                "exports": exports_data,
            })
            await update_job(db, job_id,
                             status="complete",
                             progress_percent=100,
                             progress_message="Merge complete")
            await db.commit()

        event_bus.publish(job_id, "complete", {"percent": 100, "message": "Merge complete"})

    except Exception as e:
        async with session_maker() as db:
            await update_job(db, job_id, status="failed", error=str(e))
            await db.commit()
        event_bus.publish(job_id, "error", {"message": str(e)})


@router.patch("/clips/{clip_id}")
async def update_clip_endpoint(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    allowed_fields = {"title", "description"}
    updates = {k: v for k, v in body.items() if k in allowed_fields}
    if updates:
        await update_clip(db, clip_id, **updates)
        await db.commit()

    clip = await get_clip(db, clip_id)
    return {
        "id": clip.id,
        "title": clip.title,
        "description": clip.description,
        "start_time": clip.start_time,
        "end_time": clip.end_time,
        "duration": clip.duration,
        "virality_score": clip.virality_score,
    }


MAX_TRIM_SEGMENTS = 50


def _coerce_bounds(start_raw, end_raw, label: str) -> tuple[float, float]:
    """Turn one caller-supplied pair of bounds into a usable time range.

    JSON allows the literals NaN and Infinity, and every comparison against NaN
    is false, so a range has to be checked for being a real number before any
    ordering rule can mean anything.
    """
    try:
        start = float(start_raw)
        end = float(end_raw)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400,
            detail=f"{label} has a non-numeric start or end",
        )
    if not math.isfinite(start) or not math.isfinite(end):
        raise HTTPException(
            status_code=400,
            detail=f"{label} must have a finite start and end",
        )
    if start < 0:
        raise HTTPException(
            status_code=400,
            detail=f"{label} must have a start of 0 or greater",
        )
    if end <= start:
        raise HTTPException(
            status_code=400,
            detail=f"{label} must have end greater than start",
        )
    return start, end


def _parse_segment_list(raw) -> list[tuple[float, float]]:
    """Validate a caller-supplied list of source ranges for one clip.

    The list is playback order, and that is the user's to decide: a clip may
    open on a later moment than it closes on, which is the whole point of
    arranging a story from beats. So the order is kept exactly as given and
    never sorted.

    Segments must not overlap, which is a fact about the ranges rather than
    about their position in the list - the renderer stitches them in the order
    given, so an overlap would play the same footage twice however they are
    arranged. Judging it by comparing each segment to the one before it in the
    list only works for a list that ascends, and would reject an arrangement
    that is perfectly renderable. Returns them as (start, end) pairs, in the
    order given.
    """
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="segments must be a non-empty list")
    if len(raw) > MAX_TRIM_SEGMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"a clip may be assembled from at most {MAX_TRIM_SEGMENTS} segments",
        )

    segments: list[tuple[float, float]] = []
    for index, seg in enumerate(raw):
        if not isinstance(seg, dict) or "start" not in seg or "end" not in seg:
            raise HTTPException(
                status_code=400,
                detail=f"segment {index} must be an object with start and end",
            )
        segments.append(_coerce_bounds(seg["start"], seg["end"], f"segment {index}"))

    in_source_order = sorted(segments)
    for earlier, later in zip(in_source_order, in_source_order[1:]):
        if later[0] < earlier[1]:
            raise HTTPException(
                status_code=400,
                detail="segments must not overlap, or the same moment would play twice",
            )
    return segments


def _segment_hull(segments: list[tuple[float, float]]) -> tuple[float, float]:
    """The outer bound of a clip's segments in source time.

    Segments play in the order they were arranged, which need not be
    chronological, so the bound is the smallest start and the largest end.
    Taking the first start and the last end would hand back a start later than
    the end for a clip that opens on a later moment.
    """
    return min(s for s, _ in segments), max(e for _, e in segments)


MINIMUM_CLIP_DURATION = 1.0

# How close to either end of a clip a split may be asked for. The cut is an
# offset into the rendered clip, so the first half keeps exactly that many
# seconds and the second half keeps the rest: the margin and the minimum a clip
# must keep are therefore the same number, and saying so here stops the two
# drifting into a window where the button is offered and the split refused.
MINIMUM_SPLIT_MARGIN = MINIMUM_CLIP_DURATION


def _in_seconds(value: float) -> str:
    """A duration for a person to read, without "1 seconds" in it."""
    return f"{value:g} second" + ("" if value == 1 else "s")


def _require_minimum_duration(
    segments: list[tuple[float, float]], subject: str | None = None
) -> float:
    """Reject a clip whose kept footage is shorter than the minimum.

    The minimum applies to the footage actually kept, not to the span the
    segments cover. A clip assembled from several short beats is legitimate
    even when no single beat clears the bar, and a clip whose segments are
    spread far apart can be almost entirely gap.

    Trim and split share this so the two endpoints cannot drift. `subject`
    names the piece at fault when there is more than one, as with split's
    two halves.

    Returns the total kept duration, so callers that need it do not compute
    the same number a second time.
    """
    total_duration = sum(end - start for start, end in segments)
    if total_duration >= MINIMUM_CLIP_DURATION:
        return total_duration
    detail = "Minimum clip duration is 1 second"
    if subject:
        detail = f"{detail}; the {subject} would keep only {total_duration:.2f} seconds"
    raise HTTPException(status_code=400, detail=detail)


@router.post("/clips/{clip_id}/trim")
async def trim_clip_endpoint(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    segments_raw = body.get("segments")
    start_time = body.get("start_time")
    end_time = body.get("end_time")

    if segments_raw is not None and (start_time is not None or end_time is not None):
        raise HTTPException(
            status_code=400,
            detail="provide either segments or start_time/end_time, not both",
        )

    if segments_raw is not None:
        segments = _parse_segment_list(segments_raw)
    else:
        if start_time is None or end_time is None:
            raise HTTPException(status_code=400, detail="start_time and end_time required")
        segments = [_coerce_bounds(start_time, end_time, "start_time/end_time")]

    total_duration = _require_minimum_duration(segments)

    hull_start, hull_end = _segment_hull(segments)

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Find source video
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    await download_in_thread(get_storage_backend(), storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=400, detail="Source video not found")

    # Re-render the trimmed clip (extract → crop → export per platform) via the
    # shared rendering module. Captions are skipped — subtitles are a separate download.
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    result = await render_clip(
        default_render_deps(),
        RenderRequest(
            job_id=job_id,
            name=clip_name,
            clips_dir=clips_dir,
            source_video=source_path,
            segments=segments,
            platforms=target_platforms,
            caption_enabled=False,
        ),
    )

    for exp in result.exports:
        await upsert_clip_export(
            db, clip,
            platform=exp["platform"],
            filename=exp["filename"],
            file_size_bytes=exp["file_size_bytes"],
            download_url=exp["download_url"],
        )

    await update_clip(db, clip_id,
        start_time=hull_start,
        end_time=hull_end,
        duration=total_duration,
        segments=json.dumps([{"start": s, "end": e} for s, e in segments]),
        edit_base_filename=result.edit_base.name,
        preview_url=result.preview_url,
        poster_url=result.poster_url,
    )
    await db.commit()

    return {
        "id": clip_id,
        "start_time": hull_start,
        "end_time": hull_end,
        "duration": total_duration,
        "segments": [{"start": s, "end": e} for s, e in segments],
        "status": "trimmed",
        "exports": result.exports,
    }


def _gather_words_in_segments(
    raw_words: list[dict], segments: list[tuple[float, float]]
) -> list[tuple[int, Word]]:
    """Collect the words falling inside each segment, paired with that segment,
    in the order the segments play.

    A clip is only the footage inside its segments, so a word between them is
    dialogue the viewer never hears. Filtering against the hull instead would
    keep all of it. Times stay absolute - that is the timebase every persisted
    transcript uses. Each word carries the segment it was assigned to, so a
    later rebase onto the clip's timeline uses that decision rather than making
    it again over the already-filtered list.

    Segments are allowed to touch, so a word spanning the seam overlaps two of
    them. It is only heard once, so it belongs to the earliest segment it
    overlaps and is skipped by every later one.

    A clip's segments need not run in ascending source time - manual grouping
    lets someone deliberately put a later moment first - so the sweep walks the
    segments in chronological order while carrying each one's position in the
    clip. Sweeping in the clip's own order instead would leave the pointer past
    every earlier segment and silently drop its dialogue. Scanning every word
    for every segment would be quadratic, and the words it scans are the whole
    video's - not the clip's - on the path that reads the job transcript.

    That last point is also why the sweep reads the raw entries and builds a
    ``Word`` only for the ones it keeps. What arrives here is an hour of
    speech - about nine thousand words - and what leaves is the sixty-odd
    inside a twenty-five second clip, so validating the whole transcript into
    models first spent the cost of the video to answer for the clip. A job page
    pays it once per card: 31.7 ms and 4.9 MB per clip against 1.7 ms and
    0.5 MB, and 633 ms against 33 ms for a page of twenty.
    """
    ordered = sorted(raw_words, key=lambda w: (w["start"], w["end"]))
    chronological = sorted(range(len(segments)), key=lambda i: segments[i])
    assigned: list[tuple[int, Word]] = []
    pointer = 0
    for raw in ordered:
        start, end = raw["start"], raw["end"]
        while pointer < len(chronological) and segments[chronological[pointer]][1] <= start:
            pointer += 1
        if pointer >= len(chronological):
            break
        seg_index = chronological[pointer]
        seg_start, seg_end = segments[seg_index]
        if end > seg_start and start < seg_end:
            assigned.append((seg_index, Word(text=raw["text"], start=start, end=end)))
    assigned.sort(key=lambda pair: (pair[0], pair[1].start, pair[1].end))
    return assigned


def _words_only(segment_words: list[tuple[int, Word]]) -> list[Word]:
    """Drop the segment assignment, for callers that only need the words."""
    return [w for _, w in segment_words]


def _rebase_to_clip_timeline(
    segment_words: list[tuple[int, Word]], segments: list[tuple[float, float]]
) -> list[Word]:
    """Map source-video times onto the rendered clip's own timeline.

    The rendered clip has the gaps removed, so a word is offset by the total
    duration of the segments that play before its own. Subtracting the hull
    start instead leaves every word after the first gap late by the removed
    time, and the drift compounds with each gap.

    A word can start before its segment or run past the end of it, and only the
    part inside the segment is played, so each word is trimmed to its segment
    first. Without that a word overhanging the first segment's start lands at a
    negative time, which is not a subtitle timestamp anything can render.
    """
    offsets: list[float] = []
    elapsed = 0.0
    for seg_start, seg_end in segments:
        offsets.append(elapsed - seg_start)
        elapsed += seg_end - seg_start

    rebased: list[Word] = []
    for seg_index, w in segment_words:
        seg_start, seg_end = segments[seg_index]
        offset = offsets[seg_index]
        rebased.append(Word(
            text=w.text,
            start=max(w.start, seg_start) + offset,
            end=min(w.end, seg_end) + offset,
        ))
    return rebased


class _JobTranscriptWords:
    """A job transcript's raw words, fetched and parsed once for a whole batch.

    Every clip of a job that falls back to the job transcript for its words
    reads the same document, and there is one thing that asks for a page of
    them at once: the batch version listing, whose first ask migrates every
    clip's ``Original`` entry into being. Read per clip, that is an hour of
    speech - a few hundred kilobytes - fetched, read and parsed once per card,
    to take sixty words out of it each time. With the filter below, a fresh
    twenty-clip page's batch is 1,056.8 ms against 112.3 ms.

    The lock is not only about the repetition. The fetch writes the transcript
    to one path under the job's directory, so concurrent misses race there -
    one task truncating and rewriting the file another is midway through
    reading, which surfaces as a JSON parse error inside the handler rather
    than as anything to do with concurrency.

    One of these belongs to one request. It is deliberately not a process-wide
    cache: a transcript can be corrected through ``PATCH
    /api/jobs/{id}/transcript``, and a cached copy would go on answering with
    the words the user has just replaced.
    """

    def __init__(self) -> None:
        self._by_job: dict[str, list[dict]] = {}
        self._lock = asyncio.Lock()

    async def words(self, job_id: str) -> list[dict]:
        async with self._lock:
            if job_id not in self._by_job:
                self._by_job[job_id] = await _read_job_transcript_words(job_id)
            return self._by_job[job_id]


async def _read_job_transcript_words(job_id: str) -> list[dict]:
    """Every word of a job's own transcript, flattened out of its segments."""
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    await download_in_thread(
        get_storage_backend(),
        storage_keys.job_transcript(job_id),
        transcript_path,
    )

    transcript_data = await json_io.read_json(transcript_path)
    if transcript_data is None:
        return []

    return [
        w
        for seg in transcript_data.get("segments", [])
        for w in seg.get("words", [])
    ]


async def _load_clip_transcript_segment_words(
    job_id: str,
    clip: ClipRecord,
    *,
    job_transcript: _JobTranscriptWords | None = None,
) -> list[tuple[int, Word]]:
    """Load a clip's transcript words paired with the segment each belongs to.

    Checks for a clip-specific override first.

    The override is addressed by the clip's own artifact name - the same name
    the editor writes it under. Overrides saved before the name was recorded
    live under the index-derived name, so that is tried as a fallback.

    ``job_transcript`` is how a caller resolving several clips of one job says
    so: the fallback then reads the job's transcript once for all of them
    rather than once each. A caller resolving one clip passes nothing.
    """
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    candidate_names = [clip.resolved_artifact_name]
    legacy_name = f"clip_{clip.index + 1:03d}"
    if legacy_name not in candidate_names:
        candidate_names.append(legacy_name)

    # Check for clip-specific transcript override
    for clip_name in candidate_names:
        clip_transcript_path = clips_dir / f"{clip_name}_transcript.json"
        await download_in_thread(
            get_storage_backend(),
            storage_keys.clip_transcript(job_id, clip_name),
            clip_transcript_path,
        )

        # Use clip-specific edited transcript (may contain context words beyond clip boundaries)
        clip_transcript_data = await json_io.read_json(clip_transcript_path)
        if clip_transcript_data is not None:
            all_words = clip_transcript_data.get("words", [])
            # The editor saves context words either side of the clip, and a
            # multi-segment clip also has gaps in the middle - both are dropped.
            segment_words = _gather_words_in_segments(all_words, clip.resolved_segments)
            logger.info(f"Loaded clip-specific transcript for {clip_name}: {len(segment_words)} words (filtered from {len(all_words)})")
            return segment_words

    # Fall back to original transcript
    source = job_transcript if job_transcript is not None else _JobTranscriptWords()
    raw_words = await source.words(job_id)
    return _gather_words_in_segments(raw_words, clip.resolved_segments)


@router.get("/clips/{clip_id}/transcript")
async def get_clip_transcript(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    clip_words = _words_only(await _load_clip_transcript_segment_words(job.id, clip))

    return {
        "words": [{"text": w.text, "start": w.start, "end": w.end} for w in clip_words]
    }


@router.post("/clips/{clip_id}/edit-transcript")
async def edit_clip_transcript(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    words = body.get("words", [])
    if not isinstance(words, list):
        raise HTTPException(status_code=400, detail="words must be an array")

    if not words:
        raise HTTPException(status_code=400, detail="Cannot save empty transcript. Please provide at least one word.")

    # Validate words structure
    for w in words:
        if not isinstance(w, dict) or "text" not in w or "start" not in w or "end" not in w:
            raise HTTPException(status_code=400, detail="Each word must have text, start, and end")

    logger.info(f"Editing transcript for clip {clip_id}: received {len(words)} words")
    if words:
        logger.debug(f"First word: {words[0]}, Last word: {words[-1]}")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    # Save clip-specific transcript override
    clip_transcript_path = clips_dir / f"{clip_name}_transcript.json"
    clip_transcript_data = {"words": words}
    await json_io.write_json(clip_transcript_path, clip_transcript_data)
    logger.info(f"Saved clip transcript to {clip_transcript_path} ({len(words)} words)")
    await upload_in_thread(
        get_storage_backend(),
        clip_transcript_path,
        storage_keys.clip_transcript(job_id, clip_name),
    )

    cropped_path = await _require_edit_base(clip, clips_dir)

    # Skip caption burning - subtitles available as separate download
    # The edited transcript is saved and will be used for subtitle file generation

    # Re-export for each platform (without burning captions)
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform, cropped_path, platform, export_path
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        await upload_in_thread(
            get_storage_backend(),
            export_path,
            storage_keys.clip_export(job_id, export_filename),
        )

        # Update existing export record or create new one
        await upsert_clip_export(
            db, clip,
            platform=platform,
            filename=export_filename,
            file_size_bytes=file_size,
            download_url=f"/api/clips/{job_id}/{export_filename}",
        )

        exports.append({
            "platform": platform,
            "filename": export_filename,
            "file_size_bytes": file_size,
            "download_url": f"/api/clips/{job_id}/{export_filename}",
        })

    await db.commit()

    return {
        "id": clip_id,
        "status": "re-captioned",
        "exports": exports,
    }


@router.post("/clips/{clip_id}/re-caption")
async def re_caption_clip(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    cropped_path = await _require_edit_base(clip, clips_dir)

    # Skip caption burning - subtitles available as separate download
    # Note: This endpoint now just re-exports the clip without burning captions

    # Re-export for each platform
    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]
    exports = []
    for platform in target_platforms:
        export_filename = f"{clip_name}_{platform}.mp4"
        export_path = clips_dir / export_filename
        await run_in_thread(
            exporter.export_for_platform,
            cropped_path, platform, export_path,
        )
        file_size = export_path.stat().st_size if export_path.exists() else 0
        await upload_in_thread(
            get_storage_backend(),
            export_path,
            storage_keys.clip_export(job_id, export_filename),
        )

        # Update existing export record or create new one
        await upsert_clip_export(
            db, clip,
            platform=platform,
            filename=export_filename,
            file_size_bytes=file_size,
            download_url=f"/api/clips/{job_id}/{export_filename}",
        )

        exports.append({
            "platform": platform,
            "filename": export_filename,
            "file_size_bytes": file_size,
            "download_url": f"/api/clips/{job_id}/{export_filename}",
        })

    await db.commit()

    return {
        "id": clip_id,
        "status": "re-captioned",
        "exports": exports,
    }


@router.post("/clips/{clip_id}/re-export")
async def re_export_clip(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    platforms = body.get("platforms", [])
    if not platforms:
        raise HTTPException(status_code=400, detail="platforms list required")

    return {"id": clip_id, "platforms": platforms, "status": "re-export queued"}


@router.post("/clips/{clip_id}/suggest-caption")
async def suggest_caption(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    platform = body.get("platform", "instagram")

    from app.services.caption_generator import generate_social_caption
    from app.worker import run_remote_in_thread

    caption = await run_remote_in_thread(
        generate_social_caption, clip.title, clip.description, platform
    )
    return {"caption": caption, "platform": platform}


def _partition_at_clip_offset(
    segments: list[tuple[float, float]], clip_offset: float
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Divide a clip's segments between the two halves of a split.

    The cut is expressed as an offset into the rendered clip - the position of
    the playhead in the video the user is watching, running from 0 to the
    clip's duration. That is the only way of naming a point that always has one
    answer: source time does not, because a clip may play a later moment before
    an earlier one, and because a source moment between two segments is not in
    the clip at all.

    Walking the segments in the order they play, accumulating footage as we go,
    finds the one segment the offset lands in. Everything played before it goes
    to the first half, everything after to the second, and it is itself divided
    at the matching source time. Both halves keep the order the user arranged.
    """
    first: list[tuple[float, float]] = []
    second: list[tuple[float, float]] = []
    played = 0.0
    for start, end in segments:
        length = end - start
        if played + length <= clip_offset:
            first.append((start, end))
        elif played >= clip_offset:
            second.append((start, end))
        else:
            cut = start + (clip_offset - played)
            first.append((start, cut))
            second.append((cut, end))
        played += length
    return first, second


@router.post("/clips/{clip_id}/split")
async def split_clip_endpoint(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # The cut is a position on the rendered clip, not a source time. See
    # `_partition_at_clip_offset` for why that is the only unambiguous form.
    clip_offset = body.get("clip_offset")
    if clip_offset is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "clip_offset is required: the split point is an offset into the "
                "rendered clip, in seconds from its start, not a source time"
            ),
        )

    # An offset that is not a number at all reached float() and came back out as
    # a 500. NaN does convert, and both bounds below let it through because every
    # comparison against NaN is false; it is caught after the partition, but by
    # the minimum-duration rule, which reports it as a half that "would keep only
    # nan seconds". Both are the same question asked at the wrong moment, so ask
    # it here, where the answer can say what is actually wrong with the request.
    try:
        clip_offset = float(clip_offset)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="clip_offset must be a number") from None
    if not math.isfinite(clip_offset):
        raise HTTPException(status_code=400, detail="clip_offset must be a finite number")

    clip_segments = clip.resolved_segments
    clip_length = sum(end - start for start, end in clip_segments)

    margin = _in_seconds(MINIMUM_SPLIT_MARGIN)
    if clip_offset < MINIMUM_SPLIT_MARGIN:
        raise HTTPException(
            status_code=400,
            detail=f"clip_offset must be at least {margin} after the start of the clip",
        )
    if clip_offset > clip_length - MINIMUM_SPLIT_MARGIN:
        raise HTTPException(
            status_code=400,
            detail=f"clip_offset must be at least {margin} before the end of the clip",
        )

    first_segments, second_segments = _partition_at_clip_offset(clip_segments, clip_offset)
    first_duration = _require_minimum_duration(first_segments, "first half")
    second_duration = _require_minimum_duration(second_segments, "second half")

    job_id = clip.job_id
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Find source video
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    await download_in_thread(get_storage_backend(), storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=400, detail="Source video not found")

    target_platforms = job.platforms.split(",") if job.platforms else ["instagram", "youtube", "tiktok"]

    # Determine new clip index (max existing index + 1)
    new_index = await max_clip_index(db, job_id) + 1

    # Define the two halves
    halves = [
        {
            "segments": first_segments,
            "duration": first_duration,
            "index": clip.index,
            "clip_id": clip_id,
            "is_original": True,
            # The original half keeps the name its record already carries, so
            # its preview resolves to the freshly rendered video rather than to
            # the pre-split one.
            "artifact_name": clip.resolved_artifact_name,
        },
        {
            "segments": second_segments,
            "duration": second_duration,
            "index": new_index,
            "clip_id": None,
            "is_original": False,
            "artifact_name": f"clip_{new_index + 1:03d}",
        },
    ]

    deps = default_render_deps()
    result_clips = []

    for half in halves:
        h_segments = half["segments"]
        h_start, h_end = _segment_hull(h_segments)
        h_duration = half["duration"]
        h_index = half["index"]
        clip_name = half["artifact_name"]

        # Render this half (extract → crop → export per platform) via the shared
        # rendering module. Captions skipped — subtitles are a separate download.
        render_result = await render_clip(
            deps,
            RenderRequest(
                job_id=job_id,
                name=clip_name,
                clips_dir=clips_dir,
                source_video=source_path,
                segments=h_segments,
                platforms=target_platforms,
                caption_enabled=False,
            ),
        )
        exports_data = render_result.exports

        if half["is_original"]:
            # Update the original clip
            await update_clip(db, clip_id,
                start_time=h_start,
                end_time=h_end,
                duration=h_duration,
                artifact_name=clip_name,
                segments=json.dumps([{"start": st, "end": en} for st, en in h_segments]),
                edit_base_filename=render_result.edit_base.name,
                preview_url=render_result.preview_url,
                poster_url=render_result.poster_url,
            )
            # Update export records
            for exp_data in exports_data:
                await upsert_clip_export(
                    db, clip,
                    platform=exp_data["platform"],
                    filename=exp_data["filename"],
                    file_size_bytes=exp_data["file_size_bytes"],
                    download_url=exp_data["download_url"],
                )

            result_clips.append({
                "id": clip_id,
                "index": h_index,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_duration,
                "exports": exports_data,
            })
        else:
            # Create new clip record
            new_clip = await add_clip(db, job_id, {
                "index": h_index,
                "title": f"{clip.title} (part 2)",
                "description": clip.description,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_duration,
                "artifact_name": half["artifact_name"],
                "edit_base_filename": render_result.edit_base.name,
                "segments": json.dumps([{"start": st, "end": en} for st, en in h_segments]),
                "virality_score": clip.virality_score,
                "reasoning": clip.reasoning,
                "preview_url": render_result.preview_url,
                "poster_url": render_result.poster_url,
                "exports": exports_data,
            })
            result_clips.append({
                "id": new_clip.id,
                "index": h_index,
                "start_time": h_start,
                "end_time": h_end,
                "duration": h_duration,
                "exports": exports_data,
            })

    await db.commit()

    return {
        "status": "split",
        "clips": result_clips,
    }


@router.get("/jobs/{job_id}/source-video")
async def get_source_video(
    job_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job_access(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    source_key = storage_keys.job_source(job_id)
    streamed = await stream_in_thread(
        get_storage_backend(), source_key, request.headers.get("range")
    )
    if streamed is not None:
        return streamed

    # Fall back to local file
    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    await download_in_thread(get_storage_backend(), source_key, source_path)
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source video not found")

    # Served inline, with no filename: this route feeds the clip editor's video
    # player, and naming a file turns the response into an attachment, which
    # tells the browser to save it rather than play it.
    return FileResponse(path=source_path, media_type="video/mp4")


@router.get("/jobs/{job_id}/frame")
async def get_frame(
    job_id: str,
    t: float = 0,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job_access(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    source_path = settings.data_dir / "jobs" / job_id / "source.mp4"
    await download_in_thread(get_storage_backend(), storage_keys.job_source(job_id), source_path)
    if not source_path.exists():
        raise HTTPException(status_code=404, detail="Source video not found")

    if t < 0:
        raise HTTPException(status_code=400, detail="t must be non-negative")

    # Extract a single frame as JPEG using ffmpeg
    frame_dir = settings.data_dir / "jobs" / job_id / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frame_path = frame_dir / f"frame_{t:.3f}.jpg"

    await run_in_thread(
        _extract_frame, source_path, t, frame_path
    )

    if not frame_path.exists():
        raise HTTPException(status_code=400, detail="Could not extract frame")

    return FileResponse(
        path=frame_path,
        media_type="image/jpeg",
        filename=f"frame_{t:.3f}.jpg",
    )


def _extract_frame(source_path, t, output_path):
    """Extract a single frame at time t from the source video."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", str(t),
            "-i", str(source_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )


@router.get("/clips/{clip_id}/caption-style")
async def get_clip_caption_style(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get caption style for a clip (clip-specific override or job default)."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Check for clip-specific style
    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    style_path = clips_dir / f"{clip_name}_caption_style.json"

    await download_in_thread(
        get_storage_backend(),
        storage_keys.clip_caption_style(job_id, clip_name),
        style_path,
    )

    caption_style = await json_io.read_json(style_path)
    if caption_style is not None:
        return {"caption_style": caption_style, "source": "clip"}

    # Fallback to job default
    if job.caption_style:
        caption_style = json.loads(job.caption_style)
        return {"caption_style": caption_style, "source": "job"}

    # No style configured
    raise HTTPException(status_code=404, detail="No caption style configured")


@router.post("/clips/{clip_id}/caption-style")
async def save_clip_caption_style(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Save clip-specific caption style override."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    caption_style = body.get("caption_style")
    if not isinstance(caption_style, dict):
        raise HTTPException(status_code=400, detail="caption_style must be an object")

    # Validate against CaptionStyle model
    from app.models import CaptionStyle
    try:
        CaptionStyle.model_validate(caption_style)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid caption style: {e}")

    # Save to file: clip_XXX_caption_style.json
    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    style_path = clips_dir / f"{clip_name}_caption_style.json"
    await json_io.write_json(style_path, caption_style)
    await upload_in_thread(
        get_storage_backend(),
        style_path,
        storage_keys.clip_caption_style(job_id, clip_name),
    )

    logger.info(f"Saved caption style for {clip_name}")
    return {"ok": True}


@router.post("/clips/{clip_id}/generate-captioned-edit")
async def generate_captioned_edit(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Generate a named version with current edits (optionally with burned-in captions)."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Get parameters from request body
    version_name = body.get("version_name", "").strip()
    if not version_name:
        raise HTTPException(status_code=400, detail="version_name is required")

    burn_captions = body.get("burn_captions", True)  # Default to True for backward compatibility
    if not isinstance(burn_captions, bool):
        raise HTTPException(status_code=400, detail="burn_captions must be a boolean")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    # Load version metadata
    metadata = await _load_version_metadata(job_id, clip_name)

    # Check uniqueness
    existing_names = [v["name"] for v in metadata["versions"]]
    if version_name in existing_names:
        raise HTTPException(status_code=400, detail=f"Version name '{version_name}' already exists. Please choose a unique name.")

    # Sanitize name for filename
    safe_name = _sanitize_version_name(version_name)

    # The clip's own uncaptioned video - the file its render recorded, not a name
    # guessed from a convention that only holds for single-range clips.
    cropped_path = await _require_edit_base(clip, clips_dir)

    # Load transcript words (uses edited version if exists, otherwise original)
    segment_words = await _load_clip_transcript_segment_words(job_id, clip)
    if not segment_words:
        raise HTTPException(status_code=400, detail="No transcript available")

    # Captions burn onto the cropped video, which starts at 0:00, so the burn-in
    # needs clip-relative timestamps. The loaded words stay absolute - that is the
    # timebase every persisted transcript uses.
    relative_words = _rebase_to_clip_timeline(segment_words, clip.resolved_segments)

    # Load caption style (clip-specific or job default)
    clip_style_path = clips_dir / f"{clip_name}_caption_style.json"
    await download_in_thread(
        get_storage_backend(),
        storage_keys.clip_caption_style(job_id, clip_name),
        clip_style_path,
    )

    caption_style = await json_io.read_json(clip_style_path)
    if caption_style is None:
        caption_style = json.loads(job.caption_style) if job.caption_style else None

    # A version always gets a clean render. The captioned one is produced only
    # when asked for: burning captions is a full re-encode, so doing it for a
    # caller who declined it is work nobody wanted.
    clean_filename = f"{clip_name}_clean_{safe_name}.mp4"
    captioned_filename = None

    if burn_captions:
        captioned_filename = f"{clip_name}_captioned_{safe_name}.mp4"
        captioned_path = clips_dir / captioned_filename
        await run_in_thread(
            captioner.burn_captions,
            cropped_path,
            relative_words,
            captioned_path,
            caption_style,
        )
        await upload_in_thread(
            get_storage_backend(),
            captioned_path,
            storage_keys.clip_export(job_id, captioned_filename),
        )
        logger.info(f"Created captioned version '{version_name}' for {clip_name}")

    # Generate clean version (copy of cropped video)
    clean_path = clips_dir / clean_filename
    await copy_in_thread(cropped_path, clean_path)
    await upload_in_thread(
        get_storage_backend(),
        clean_path,
        storage_keys.clip_export(job_id, clean_filename),
    )
    logger.info(f"Created clean version '{version_name}' for {clip_name}")

    # Save versioned transcript (absolute source timestamps)
    transcript_filename = f"{clip_name}_transcript_{safe_name}.json"
    transcript_path = clips_dir / transcript_filename
    await json_io.write_json(
        transcript_path,
        {"words": [{"text": w.text, "start": w.start, "end": w.end} for w in _words_only(segment_words)]},
    )
    await upload_in_thread(
        get_storage_backend(),
        transcript_path,
        storage_keys.clip_export(job_id, transcript_filename),
    )

    # Save versioned caption style if exists
    style_filename = None
    if clip_style_path.exists():
        style_filename = f"{clip_name}_caption_style_{safe_name}.json"
        style_versioned_path = clips_dir / style_filename
        await json_io.copy_text(clip_style_path, style_versioned_path)
        await upload_in_thread(
            get_storage_backend(),
            style_versioned_path,
            storage_keys.clip_export(job_id, style_filename),
        )

    # Add to version metadata
    version_entry = {
        "name": version_name,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "captioned_filename": captioned_filename,  # Filename with captions
        "clean_filename": clean_filename,  # Filename without captions
        "transcript_filename": transcript_filename,
        "caption_style_filename": style_filename,
        "timebase": "absolute",
        "boundaries": {
            "start_time": clip.start_time,
            "end_time": clip.end_time,
            "segments": [{"start": s, "end": e} for s, e in clip.resolved_segments],
        }
    }
    metadata["versions"].append(version_entry)
    metadata["active_version"] = version_name  # Set as active

    # Save metadata
    await _save_version_metadata(job_id, clip_name, metadata)

    return {
        "ok": True,
        "version_name": version_name,
        "captioned_filename": captioned_filename,
        "clean_filename": clean_filename,
        "captioned_url": (
            f"/api/clips/{job_id}/{captioned_filename}" if captioned_filename else None
        ),
        "clean_url": f"/api/clips/{job_id}/{clean_filename}",
    }


async def _clip_versions(
    clip, *, job_transcript: _JobTranscriptWords | None = None
) -> dict:
    """The saved versions of one clip, migrating its ``Original`` entry into
    being the first time anybody asks.

    This is the body of both version listings - the one clip a card asks about
    and the whole page a batch asks about - because the migration must happen
    once per clip however it is reached.

    ``job_transcript`` is the batch's shared read of the job transcript, which
    the migration falls back to for a clip nobody has edited - which is every
    clip the pipeline renders, so on a fresh job page it is every card.
    """
    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = await _load_version_metadata(job_id, clip_name)

    # Auto-migrate original captioned version if no versions exist yet
    if len(metadata["versions"]) == 0:
        original_captioned_path = clips_dir / f"{clip_name}_captioned.mp4"
        # Whether the clip has a captioned render, asked rather than fetched.
        # This is a yes/no about a video: pulling it back to look at it cost the
        # whole file, once per clip, on a page that mounts a card per clip.
        has_captioned = await have_object_in_thread(
            get_storage_backend(),
            storage_keys.clip_captioned(job_id, clip_name),
            original_captioned_path,
        )

        if has_captioned:
            logger.info(f"Auto-migrating original captioned version for {clip_name}")

            # Check if original transcript exists (clip-specific edited version)
            original_transcript_path = clips_dir / f"{clip_name}_transcript.json"
            await download_in_thread(
                get_storage_backend(),
                storage_keys.clip_transcript(job_id, clip_name),
                original_transcript_path,
            )

            # If no clip-specific transcript, we'll reference the original job transcript
            # but we need to save it as a versioned file for consistency
            transcript_filename = f"{clip_name}_transcript_original.json"
            transcript_version_path = clips_dir / transcript_filename

            if original_transcript_path.exists():
                # Use edited transcript
                await json_io.copy_text(original_transcript_path, transcript_version_path)
            else:
                # Extract from job transcript
                words = _words_only(
                    await _load_clip_transcript_segment_words(
                        job_id, clip, job_transcript=job_transcript
                    )
                )
                await json_io.write_json(transcript_version_path, {
                    "words": [{"text": w.text, "start": w.start, "end": w.end} for w in words]
                })

            await upload_in_thread(
                get_storage_backend(),
                transcript_version_path,
                storage_keys.clip_export(job_id, transcript_filename),
            )

            # Check if original caption style exists
            style_filename = None
            original_style_path = clips_dir / f"{clip_name}_caption_style.json"
            await download_in_thread(
                get_storage_backend(),
                storage_keys.clip_caption_style(job_id, clip_name),
                original_style_path,
            )

            if original_style_path.exists():
                style_filename = f"{clip_name}_caption_style_original.json"
                style_version_path = clips_dir / style_filename
                await json_io.copy_text(original_style_path, style_version_path)
                await upload_in_thread(
                    get_storage_backend(),
                    style_version_path,
                    storage_keys.clip_export(job_id, style_filename),
                )

            # Get file creation time or use current time
            try:
                created_at = datetime.fromtimestamp(original_captioned_path.stat().st_mtime).isoformat() + "Z"
            except Exception:
                created_at = datetime.utcnow().isoformat() + "Z"

            # The clean side of the Original version is the clip's own
            # uncaptioned render, named rather than copied. A saved version gets
            # a snapshot of its own because its render is its own; "Original" is
            # by definition the clip as it stands, and the captioned side of
            # this same entry has always named the clip's own file. Copying only
            # the clean half bought no snapshot the other half already gave up,
            # and it cost a fetch of the whole video, a second copy of it on
            # disk and an upload of that copy - per clip, on a page that mounts
            # a card per clip.
            #
            # A clip that does not record which file holds its uncaptioned video
            # gets a version with no clean file rather than a guess, which the
            # listing already copes with.
            original_clean_filename = clip.resolved_edit_base_filename

            # Create version entry for original
            original_version = {
                "name": "Original",
                "created_at": created_at,
                "captioned_filename": f"{clip_name}_captioned.mp4",
                "clean_filename": original_clean_filename,
                "transcript_filename": transcript_filename,
                "caption_style_filename": style_filename,
                "timebase": "absolute",
                "boundaries": {
                    "start_time": clip.start_time,
                    "end_time": clip.end_time,
                    "segments": [{"start": s, "end": e} for s, e in clip.resolved_segments],
                }
            }

            metadata["versions"].append(original_version)
            metadata["active_version"] = "Original"

            # Save updated metadata
            await _save_version_metadata(job_id, clip_name, metadata)

            logger.info(f"Successfully migrated original version for {clip_name}")

    return {
        "versions": metadata["versions"],
        "active_version": metadata["active_version"]
    }


@router.get("/clips/versions")
async def list_versions_for_clips(
    ids: str = Query(..., description="Comma-separated clip ids"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """The saved versions of a whole page of clips, in one request.

    Every clip card asks for its own versions the moment it mounts, so a job
    page of twenty clips used to send twenty requests - each paying the auth
    check, the clip fetch and the access decision over again to read one small
    document. Asked as a batch, that prologue is paid once: the clips come back
    in three statements however long the list is (`clip_repository.get_clips`)
    and the access decision is made once per distinct project.

    A clip that is unknown or not this caller's is simply absent from the
    answer rather than refusing the whole batch, which is what the two batch
    *mutations* do. Absent is absent, so the two stay indistinguishable to the
    caller either way, and a page whose clip was deleted a moment ago still
    renders the rest.
    """
    clip_ids = [cid for cid in (i.strip() for i in ids.split(",")) if cid]
    if not clip_ids:
        raise HTTPException(status_code=400, detail="At least 1 clip id is required")
    if len(clip_ids) > MAX_VERSION_BATCH:
        raise HTTPException(
            status_code=400,
            detail=f"At most {MAX_VERSION_BATCH} clip ids may be asked for at once",
        )

    by_id = await get_clips(db, clip_ids)
    allowed = await can_access_jobs(db, [c.job for c in by_id.values()], user)
    clips = [
        by_id[cid] for cid in dict.fromkeys(clip_ids)
        if cid in by_id and by_id[cid].job_id in allowed
    ]

    # Each clip's document is its own object, so the batch still reads one per
    # clip - what it no longer pays is a round trip, an auth check and a clip
    # fetch per clip. The reads overlap, bounded so a library page of a hundred
    # clips cannot open a hundred connections to the store at once.
    limit = asyncio.Semaphore(VERSION_BATCH_CONCURRENCY)
    # A clip nobody has edited takes its Original entry's words from the job
    # transcript, and on a fresh page that is every card - the same document,
    # read and parsed once per clip. This is the batch's one read of it.
    job_transcript = _JobTranscriptWords()

    async def _one(clip):
        async with limit:
            return await _clip_versions(clip, job_transcript=job_transcript)

    answers = await asyncio.gather(*(_one(clip) for clip in clips))
    return {"clips": {clip.id: answer for clip, answer in zip(clips, answers)}}


@router.get("/clips/{clip_id}/versions")
async def list_clip_versions(
    clip_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """List all saved versions for a clip."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    if not await can_access_job(db, clip.job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    return await _clip_versions(clip)


@router.post("/clips/{clip_id}/active-version")
async def set_active_version(
    clip_id: str,
    body: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Set which version is active for preview."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    version_name = body.get("version_name")
    if not version_name:
        raise HTTPException(status_code=400, detail="version_name is required")

    clip_name = clip.resolved_artifact_name
    metadata = await _load_version_metadata(clip.job_id, clip_name)

    # Validate version exists
    if version_name not in [v["name"] for v in metadata["versions"]]:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Set as active
    metadata["active_version"] = version_name
    await _save_version_metadata(clip.job_id, clip_name, metadata)

    return {"ok": True, "active_version": version_name}


async def _job_word_starts(job_id: str) -> list[float]:
    """Every word start in the job transcript, in absolute source time."""
    transcript_path = settings.data_dir / "jobs" / job_id / "transcript.json"
    await download_in_thread(
        get_storage_backend(),
        storage_keys.job_transcript(job_id),
        transcript_path,
    )
    transcript_data = await json_io.read_json(transcript_path)
    if transcript_data is None:
        return []

    return [
        w["start"]
        for seg in transcript_data.get("segments", [])
        for w in seg.get("words", [])
    ]


async def _to_absolute_words(
    words: list[dict], version: dict, boundaries: dict, job_id: str
) -> list[dict]:
    """Normalise a version transcript to absolute source timestamps.

    Versions written before the `timebase` marker stored clip-relative times for
    edited versions and absolute times for the auto-migrated `Original`, with
    nothing on disk to tell the two apart. Both readings were produced by
    filtering to the clip's own range, so start by asking which one lands inside
    that range. When both do - a clip whose words all sit late enough that the
    unshifted times also fall within the boundaries - fall back to the job
    transcript: edits only ever changed word text, never timings, so the correct
    reading is the one whose timestamps line up with real words.
    """
    if not words or version.get("timebase") == "absolute":
        return words

    start_time = boundaries["start_time"]
    end_time = boundaries["end_time"]
    shifted = [
        {**w, "start": w["start"] + start_time, "end": w["end"] + start_time}
        for w in words
    ]

    def fits_clip(candidate: list[dict]) -> bool:
        return (
            min(w["start"] for w in candidate) >= start_time - 1.0
            and max(w["end"] for w in candidate) <= end_time + 1.0
        )

    as_is_fits = fits_clip(words)
    shifted_fits = fits_clip(shifted)
    if as_is_fits != shifted_fits:
        return words if as_is_fits else shifted

    if not as_is_fits:
        return words  # neither reading fits; leave the file as written

    job_starts = await _job_word_starts(job_id)
    if not job_starts:
        return words

    def alignment(candidate: list[dict]) -> int:
        return sum(
            1
            for w in candidate
            if any(abs(w["start"] - s) < 0.05 for s in job_starts)
        )

    return shifted if alignment(shifted) > alignment(words) else words


@router.get("/clips/{clip_id}/version/{version_name}")
async def get_clip_version_data(
    clip_id: str,
    version_name: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Get transcript, caption style, and boundaries for a specific version."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = await _load_version_metadata(job_id, clip_name)

    # Find version
    version = next((v for v in metadata["versions"] if v["name"] == version_name), None)
    if not version:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Boundaries predate some metadata files; fall back to the clip's own range
    boundaries = version.get("boundaries") or {
        "start_time": clip.start_time,
        "end_time": clip.end_time,
    }
    if not boundaries.get("segments"):
        boundaries["segments"] = [
            {"start": boundaries["start_time"], "end": boundaries["end_time"]}
        ]

    # Load transcript, normalised to absolute source timestamps
    transcript_path = clips_dir / version["transcript_filename"]
    await download_in_thread(
        get_storage_backend(),
        storage_keys.clip_export(job_id, version["transcript_filename"]),
        transcript_path,
    )
    version_transcript = await json_io.read_json(transcript_path)
    words = version_transcript["words"] if version_transcript else []
    words = await _to_absolute_words(words, version, boundaries, job_id)

    # Load caption style
    caption_style = None
    if version["caption_style_filename"]:
        style_path = clips_dir / version["caption_style_filename"]
        await download_in_thread(
            get_storage_backend(),
            storage_keys.clip_export(job_id, version["caption_style_filename"]),
            style_path,
        )
        caption_style = await json_io.read_json(style_path)

    return {
        "version_name": version_name,
        "words": words,
        "caption_style": caption_style,
        "boundaries": boundaries,
        "created_at": version["created_at"]
    }


@router.delete("/clips/{clip_id}/version/{version_name}")
async def delete_clip_version(
    clip_id: str,
    version_name: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Delete a saved version and its associated files."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"

    metadata = await _load_version_metadata(job_id, clip_name)

    # Find version entry by name
    version = next((v for v in metadata["versions"] if v["name"] == version_name), None)
    if not version:
        raise HTTPException(status_code=404, detail=f"Version '{version_name}' not found")

    # Delete associated files (local + R2), except the ones the clip's own
    # render wrote. The auto-migrated "Original" entry names those rather than
    # snapshots of them - its captioned side always has - so removing them here
    # would take the clip's body and its edit base with the version, leaving a
    # clip that cannot be played and cannot be re-captioned. A version's own
    # files carry its name and are its to remove.
    own_renders = _clip_own_renders(clip)
    file_keys = ["captioned_filename", "clean_filename", "transcript_filename", "caption_style_filename"]
    for key in file_keys:
        filename = version.get(key)
        if filename and filename not in own_renders:
            local_path = clips_dir / filename
            local_path.unlink(missing_ok=True)
            await delete_in_thread(
                get_storage_backend(), storage_keys.clip_export(job_id, filename)
            )

    # Remove version from list
    metadata["versions"] = [v for v in metadata["versions"] if v["name"] != version_name]

    # If deleted version was the active one, fall back
    if metadata["active_version"] == version_name:
        if metadata["versions"]:
            metadata["active_version"] = metadata["versions"][-1]["name"]
        else:
            metadata["active_version"] = None

    await _save_version_metadata(job_id, clip_name, metadata)

    return {
        "ok": True,
        "deleted_version": version_name,
        "active_version": metadata["active_version"],
        "versions_remaining": len(metadata["versions"]),
    }


@router.get("/clips/{clip_id}/poster")
async def get_clip_poster(
    clip_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """This clip's poster still, cut on the first ask if it was never cut.

    A render cuts a poster for every clip it produces, but every clip rendered
    before posters existed has none - and a card with no poster has to load the
    video to draw anything. ``preload="metadata"`` is what a browser does about
    that, and it is nothing like as cheap as it sounds: Chrome asks for the whole
    file and reads about 6 MB of a 21 MB clip before hanging up, so twenty cards
    is 122 MB and twenty video requests *per page view*, for ever.

    So the poster is cut here instead, off the clip's edit base, the same file
    and the same still a render would have produced - the card opens on the
    clip's clean view and a poster carrying captions over a video that plays none
    is a picture of a different clip. The cut happens once: the still is stored
    beside the clip's other files and recorded on the clip, so the next page
    names it directly and never reaches this handler again.

    404 means there is no video to cut from - a clip whose edit base is gone, or
    one made of several ranges that was rendered before the render recorded which
    file holds it. That clip's clean view cannot be played either, so there is
    nothing a first frame would have shown.
    """
    clip = await get_clip(db, clip_id)
    if not clip or not await can_access_job(db, clip.job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    job_id = clip.job_id
    clip_name = clip.resolved_artifact_name
    filename = f"{clip_name}_poster.jpg"
    key = storage_keys.clip_poster(job_id, clip_name)
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    poster_path = clips_dir / filename
    backend = get_storage_backend()

    if not await have_object_in_thread(backend, key, poster_path):
        async with _poster_cut_slots():
            # Somebody else may have cut it while this request waited for a slot.
            if not await have_object_in_thread(backend, key, poster_path):
                if not await _cut_clip_poster(clip, clips_dir, poster_path, key):
                    raise HTTPException(status_code=404, detail="No poster for this clip")

    url = f"/api/clips/{job_id}/{filename}"
    if clip.poster_url != url:
        # Record it so the next payload names the file and this handler is never
        # reached for this clip again. The clip is already loaded here, so this
        # is the write on its own rather than a fetch and a write.
        clip.poster_url = url
        await db.commit()

    streamed = await stream_in_thread(backend, key, request.headers.get("range"))
    if streamed is not None:
        return streamed
    if not poster_path.exists():
        raise HTTPException(status_code=404, detail="No poster for this clip")
    # Typed from the name, the same answer the store was given at upload, so
    # both storage modes serve the still as the same thing.
    return FileResponse(
        path=poster_path, media_type=media_type_for(filename) or "image/jpeg"
    )


async def _cut_clip_poster(clip, clips_dir: Path, poster_path: Path, key: str) -> bool:
    """Cut and store one clip's poster, or answer False if it will not cut.

    Best-effort in the same way a render's own poster is: a clip without one
    still plays, so nothing here is allowed to be an error the caller has to
    handle. The still comes off the edit base rather than off the finished video
    for the reason the render gives - see ``clip_renderer.render_clip``.
    """
    try:
        base_path = await _require_edit_base(clip, clips_dir)
    except HTTPException:
        return False

    try:
        await run_in_thread(write_frame_thumbnail, base_path, 0.0, poster_path)
    except Exception:
        logger.warning("Could not cut a poster for clip %s", clip.id)
        return False

    await upload_in_thread(get_storage_backend(), poster_path, key)
    return True


@router.get("/clips/{clip_id}/subtitle")
async def download_clip_subtitle(
    clip_id: str,
    format: str = "srt",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Download subtitle file for a clip in SRT or VTT format."""
    clip = await get_clip(db, clip_id)
    if not clip:
        raise HTTPException(status_code=404, detail="Clip not found")

    job = clip.job
    if not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Clip not found")

    # Validate format
    format = format.lower()
    if format not in ["srt", "vtt"]:
        raise HTTPException(status_code=400, detail="Format must be 'srt' or 'vtt'")

    # Subtitles play against the rendered clip, so the words are gathered per
    # segment and rebased onto that timeline. This shares the same loader every
    # other consumer uses rather than reading the transcript its own way.
    clip_name = clip.resolved_artifact_name
    words = _rebase_to_clip_timeline(
        await _load_clip_transcript_segment_words(clip.job_id, clip),
        clip.resolved_segments,
    )

    if not words:
        raise HTTPException(status_code=404, detail="No transcript available for this clip")

    # Generate subtitle content
    if format == "srt":
        content = subtitle_generator.generate_srt(words)
        media_type = "application/x-subrip"
        extension = "srt"
    else:  # vtt
        content = subtitle_generator.generate_vtt(words)
        media_type = "text/vtt"
        extension = "vtt"

    # Create filename
    filename = f"{clip.title or clip_name}.{extension}".replace(" ", "_")

    # Return as downloadable file
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/clips/{job_id}/{filename}")
async def download_clip(
    job_id: str,
    filename: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    job = await get_job_access(db, job_id)
    if not job or not await can_access_job(db, job, user):
        raise HTTPException(status_code=404, detail="Job not found")

    # Prevent path traversal
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    clip_key = storage_keys.clip_export(job_id, filename)
    streamed = await stream_in_thread(
        get_storage_backend(), clip_key, request.headers.get("range")
    )
    if streamed is not None:
        return streamed

    clip_dir = (settings.data_dir / "jobs" / job_id / "clips").resolve()
    clip_path = (clip_dir / filename).resolve()
    if not str(clip_path).startswith(str(clip_dir) + "/"):
        raise HTTPException(status_code=400, detail="Invalid filename")
    try:
        stat_result = os.stat(clip_path)
    except OSError:
        raise HTTPException(status_code=404, detail="Clip not found") from None

    # The point of the old "no-store" here was that a clip's files are rewritten
    # in place - re-caption a clip and {name}_captioned.mp4 is different video
    # under the same name - so a browser holding yesterday's copy must not show
    # it. Forbidding the copy is one way to get that and the expensive one: a
    # card's poster and a clip's whole video came down again on every page view.
    # Revalidating gets the same guarantee for a round trip with no body, and
    # the validator moves the moment a render rewrites the file, because it is
    # this file's own size and modification time - the very string the response
    # below carries, so the two answers name the same version.
    etag = http_cache.etag_for_stat(stat_result)
    if http_cache.is_unchanged(request.headers.get("if-none-match"), etag):
        return http_cache.not_modified(etag)

    # Everything a render writes under a job's clips directory comes back
    # through here, and not all of it is video - a clip's poster is a JPEG. The
    # type comes from the name, the same answer the object store was given when
    # the file was uploaded, so the two modes serve the file as the same thing.
    response = FileResponse(
        path=clip_path,
        media_type=media_type_for(filename) or "application/octet-stream",
        filename=filename,
        stat_result=stat_result,
    )
    response.headers["Cache-Control"] = http_cache.CACHE_CONTROL
    return response
