"""The Clip-rendering module — the single home for turning source time ranges
into a captioned, platform-exported clip.

The sequence (cut-and-crop → optional caption per segment → optional multi-segment
merge → optional audio mix → optional intro/outro overlays → export per platform →
export records) lived inline in the pipeline's per-clip processing and was
re-implemented across several clip-editing route handlers. It now lives here once.

The module owns threading (``run_in_thread``) and storage-key construction. It does
NOT own progress reporting or persistence — callers supply an optional ``on_step``
hook for progress and persist the returned export records themselves.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from app.services import storage_keys
from app.services.storage import copy_in_thread, download_in_thread, upload_in_thread

OnStep = Callable[[str, str], Awaitable[None]]


@dataclass
class RenderDeps:
    """Collaborators the renderer needs. ``PipelineDeps`` is structurally a
    superset, so the pipeline can pass its own deps directly."""

    cropper: Any
    captioner: Any
    merger: Any
    audio_mixer: Any
    overlay: Any
    exporter: Any
    run_in_thread: Callable[..., Awaitable[Any]]
    storage_backend_factory: Callable[[], Any]
    session_maker: Any
    data_dir: Path


def default_render_deps() -> RenderDeps:
    """Production deps wired to the real service modules — for route callers."""
    from app.config import settings
    from app.database import AsyncSessionLocal
    from app.services import audio_mixer, captioner, cropper, exporter, merger, overlay
    from app.services.storage import get_storage_backend
    from app.worker import run_in_thread

    return RenderDeps(
        cropper=cropper,
        captioner=captioner,
        merger=merger,
        audio_mixer=audio_mixer,
        overlay=overlay,
        exporter=exporter,
        run_in_thread=run_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=AsyncSessionLocal,
        data_dir=settings.data_dir,
    )


@dataclass
class RenderRequest:
    job_id: str
    name: str  # base clip filename stem, e.g. "clip_001"
    clips_dir: Path
    source_video: Path
    segments: list[tuple[float, float]]
    platforms: list[str]
    transcript: Any | None = None
    caption_enabled: bool = True
    caption_style: dict | None = None
    audio_config: dict | None = None
    overlay_config: dict | None = None
    transition: str = "cut"
    max_export_duration: float | None = None


@dataclass
class RenderResult:
    final_video: Path
    exports: list[dict]
    # What a viewer plays. It names the clip's own preview file when the render
    # decorated the clip, and the clip's body when it did not - the two hold the
    # same video in that case, and a second copy of it is worth nothing.
    preview_url: str
    # The clip's whole video, cropped and without captions - the file a later
    # edit (a captioned version) is burned from. Written for every segment shape,
    # so no caller has to work out a name from the segment count.
    edit_base: Path


async def _noop(step: str, message: str) -> None:
    return None


async def _resolve_audio_track(deps: RenderDeps, track_id: str) -> Path | None:
    from app.db_models import AudioTrack

    async with deps.session_maker() as db:
        result = await db.execute(select(AudioTrack).where(AudioTrack.id == track_id))
        track = result.scalar_one_or_none()
        if track:
            local_path = deps.data_dir / "projects" / track.project_id / "audio" / track.filename
            await download_in_thread(
                deps.storage_backend_factory(),
                storage_keys.project_audio(track.project_id, track.filename),
                local_path,
            )
            return local_path
    return None


async def _resolve_overlay(
    deps: RenderDeps, overlay_id: str | None, duration: float
) -> tuple[Path | None, str | None, float]:
    from app.db_models import Overlay

    if not overlay_id:
        return None, None, duration
    async with deps.session_maker() as db:
        result = await db.execute(select(Overlay).where(Overlay.id == overlay_id))
        ov = result.scalar_one_or_none()
        if ov:
            path = deps.data_dir / "projects" / ov.project_id / "overlays" / ov.filename
            await download_in_thread(
                deps.storage_backend_factory(),
                storage_keys.project_overlay(ov.project_id, ov.filename),
                path,
            )
            return path, ov.media_type, (ov.duration if ov.media_type == "video" else duration)
    return None, None, duration


async def export_video(
    deps: RenderDeps,
    *,
    job_id: str,
    name: str,
    clips_dir: Path,
    source_video: Path,
    platforms: list[str],
    max_export_duration: float | None = None,
    on_step: OnStep | None = None,
) -> list[dict]:
    """Export a finished video for each platform, upload it, and return the
    export-record dicts. The shared tail used by ``render_clip`` and by merge."""
    step = on_step or _noop
    await step("export_start", "Starting export...")

    exports: list[dict] = []
    for platform in platforms:
        await step("export", f"Exporting for {platform}...")
        filename = f"{name}_{platform}.mp4"
        export_path = clips_dir / filename
        args = [deps.exporter.export_for_platform, source_video, platform, export_path]
        if max_export_duration is not None:
            args.append(max_export_duration)
        await deps.run_in_thread(*args)
        file_size = export_path.stat().st_size if export_path.exists() else 0
        await upload_in_thread(
            deps.storage_backend_factory(),
            export_path,
            storage_keys.clip_export(job_id, filename),
        )
        exports.append(
            {
                "platform": platform,
                "filename": filename,
                "file_size_bytes": file_size,
                "download_url": f"/api/clips/{job_id}/{filename}",
            }
        )
    return exports


def _clear_previous_intermediates(clips_dir: Path, name: str) -> None:
    """Remove the working files a previous render of this clip left behind.

    A render is free to write fewer segment files than the one before it, and
    whatever the earlier render left is not part of this clip any more. Leaving
    those files is how a later step ends up reading a video of a shape the clip
    no longer has, which fails as wrong output rather than as an error.

    The clip's finished files are left alone: the per-platform exports, the saved
    versions and the preview are all rewritten by this render or belong to the
    user, and deleting them up front would take them away for the whole time the
    render runs - and for good if it fails.
    """
    if not clips_dir.exists():
        return
    doomed = [
        # No render writes a _raw.mp4 any more - the cut and the crop are one
        # pass. Clips rendered before that are still sitting next to one, and it
        # is a whole source-resolution copy of the range, so it stays on the list.
        clips_dir / f"{name}_raw.mp4",
        clips_dir / f"{name}_merged.mp4",
        clips_dir / f"{name}_mixed.mp4",
        clips_dir / f"{name}_overlaid.mp4",
        *clips_dir.glob(f"{name}_seg[0-9][0-9]_*.mp4"),
    ]
    for path in doomed:
        path.unlink(missing_ok=True)


async def render_clip(
    deps: RenderDeps, request: RenderRequest, *, on_step: OnStep | None = None
) -> RenderResult:
    """Render one clip from its source segments and export it per platform.

    Single-segment clips skip the merge step; multi-segment (story) clips stitch
    their captioned segments together. Caption/audio/overlay are applied only when
    requested. Returns the final video, the per-platform export records, and the
    preview URL.
    """
    step = on_step or _noop
    multi_segment = len(request.segments) > 1
    captions_enabled = request.caption_enabled and request.transcript is not None
    _clear_previous_intermediates(request.clips_dir, request.name)

    # Step A: cut-and-crop + optional caption, per segment
    segment_outputs: list[Path] = []
    cropped_outputs: list[Path] = []
    for seg_idx, (seg_start, seg_end) in enumerate(request.segments):
        seg_suffix = f"_seg{seg_idx:02d}" if multi_segment else ""
        seg_name = f"{request.name}{seg_suffix}"

        await step("crop", f"Cutting and cropping segment {seg_idx + 1}...")
        cropped_path = request.clips_dir / f"{seg_name}_cropped.mp4"
        await deps.run_in_thread(
            deps.cropper.crop_range_to_vertical,
            request.source_video,
            seg_start,
            seg_end,
            cropped_path,
        )
        cropped_outputs.append(cropped_path)

        if captions_enabled:
            await step("caption", f"Captioning segment {seg_idx + 1}...")
            words = request.transcript.get_words_in_range(seg_start, seg_end)
            captioned_path = request.clips_dir / f"{seg_name}_captioned.mp4"
            await deps.run_in_thread(
                deps.captioner.burn_captions,
                cropped_path,
                words,
                captioned_path,
                request.caption_style,
            )
            segment_outputs.append(captioned_path)
        else:
            await step("caption_skipped", "Skipping caption burn-in...")
            segment_outputs.append(cropped_path)

    # Step B: the clip's whole video without captions, under one name whatever
    # its segment shape. A single-range clip already has it - its crop. A
    # multi-segment one needs its crops stitched, and that stitch is worth a pass
    # of its own: without it there is no file holding the clip as the viewer sees
    # it, and the only way to caption the clip later is to guess at a leftover.
    #
    # The stitch is always a plain cut, whatever transition the clip carries,
    # because this file has to run on the clip's nominal timeline - the plain sum
    # of its segment durations. That is the only timeline the stored transcript
    # can be rebased onto: a caption burn later offsets each word by the
    # durations of the segments before it. A crossfade eats fade_duration of
    # running time at every join, so a crossfaded base with those timings would
    # drift late, and further behind at every further join.
    edit_base = request.clips_dir / f"{request.name}_cropped.mp4"
    if multi_segment:
        await step("merging", "Stitching the clip video...")
        await deps.run_in_thread(deps.merger.merge_clips, cropped_outputs, edit_base, "cut")
    await upload_in_thread(
        deps.storage_backend_factory(),
        edit_base,
        storage_keys.clip_cropped(request.job_id, request.name),
    )

    # Step B2: the video a viewer actually watches, which always carries the
    # clip's transition. That is a different job from the edit base above, so it
    # is a different file whenever the two would differ: when captions were
    # burned the inputs are the captioned segments rather than bare crops, and
    # when the clip crossfades the joins are fades rather than cuts. Only a
    # captions-off clip that asked for a plain cut gets both from the one stitch.
    transition = request.transition or "cut"
    if multi_segment and (captions_enabled or transition != "cut"):
        await step("merging", f"Merging {len(segment_outputs)} segments...")
        merged_path = request.clips_dir / f"{request.name}_merged.mp4"
        await deps.run_in_thread(
            deps.merger.merge_clips, segment_outputs, merged_path, transition
        )
        final_video = merged_path
    elif multi_segment:
        final_video = edit_base
    else:
        final_video = segment_outputs[0]

    # Step B3: the clip's body - captioned, and carrying the clip's transition,
    # but with none of the decoration the stages below add. Written under one
    # name whatever the clip's segment shape, for the same reason as the edit
    # base above: a caller that wants this file should not have to work out its
    # name from the number of segments. A compilation stitches these, because an
    # intro card belongs to the clip it introduces, not to every clip in a
    # sequence - merging decorated clips would play the intro once per clip.
    body_path = request.clips_dir / f"{request.name}_captioned.mp4"
    if final_video != body_path:
        await copy_in_thread(final_video, body_path)
    await upload_in_thread(
        deps.storage_backend_factory(),
        body_path,
        storage_keys.clip_captioned(request.job_id, request.name),
    )

    # Whether anything below has changed the video since the body was written.
    # A clip with no music and no intro/outro is finished the moment its body
    # is, and then the preview below is that same video under a second name.
    decorated = False

    # Step C: optional background-music mix
    if request.audio_config and request.audio_config.get("audio_track_id"):
        audio_track_path = await _resolve_audio_track(deps, request.audio_config["audio_track_id"])
        if audio_track_path and audio_track_path.exists():
            await step("mixing", "Adding background music...")
            mixed_path = request.clips_dir / f"{request.name}_mixed.mp4"
            await deps.run_in_thread(
                deps.audio_mixer.mix_audio,
                final_video,
                audio_track_path,
                mixed_path,
                request.audio_config.get("volume", 0.15),
                request.audio_config.get("fade_in_seconds", 1.0),
                request.audio_config.get("fade_out_seconds", 1.0),
            )
            final_video = mixed_path
            decorated = True

    # Step D: optional intro/outro overlays
    if request.overlay_config:
        intro_path, intro_media, intro_dur = await _resolve_overlay(
            deps,
            request.overlay_config.get("intro_overlay_id"),
            request.overlay_config.get("intro_duration", 2.0),
        )
        outro_path, outro_media, outro_dur = await _resolve_overlay(
            deps,
            request.overlay_config.get("outro_overlay_id"),
            request.overlay_config.get("outro_duration", 3.0),
        )
        if intro_path or outro_path:
            await step("overlays", "Adding intro/outro...")
            overlaid_path = request.clips_dir / f"{request.name}_overlaid.mp4"
            await deps.run_in_thread(
                deps.overlay.apply_overlays,
                final_video,
                overlaid_path,
                intro_path,
                intro_media,
                intro_dur,
                outro_path,
                outro_media,
                outro_dur,
            )
            final_video = overlaid_path
            decorated = True

    # The preview: the finished clip, taken here at the end because the music mix
    # and the intro/outro overlays each replace the final video. The preview is
    # the only version of a clip most people watch, so it has to be the one they
    # will get - a preview missing the track someone just added reads as a failed
    # mix rather than as a preview that stops short.
    #
    # A decorated clip gets a file of its own for that, because the body must
    # stay undecorated: a compilation stitches bodies, and stitching decorated
    # ones would play the intro card once per clip. The object store gets that
    # file under its own key; local mode has no upload step, so the local file
    # has to be sitting at that name too or the preview serves nothing at all.
    #
    # A clip that neither mixes music nor carries an intro or outro - which is
    # every clip a job renders unless somebody asked for one - is finished the
    # moment its body is, and there the two files hold the same bytes. Writing
    # the second is a whole-video copy on disk and a whole-video upload to the
    # store, per clip, for a file nothing can tell apart from the one beside it,
    # so the preview simply names the body instead. That is already the name the
    # UI falls back to for a clip rendered before the preview had a file at all.
    if decorated:
        preview_path = request.clips_dir / f"{request.name}_preview.mp4"
        await copy_in_thread(final_video, preview_path)
        await upload_in_thread(
            deps.storage_backend_factory(),
            preview_path,
            storage_keys.clip_preview(request.job_id, request.name),
        )
        preview_name = preview_path.name
    else:
        preview_name = body_path.name

    # Step E: export per platform (shared tail)
    exports = await export_video(
        deps,
        job_id=request.job_id,
        name=request.name,
        clips_dir=request.clips_dir,
        source_video=final_video,
        platforms=request.platforms,
        max_export_duration=request.max_export_duration,
        on_step=step,
    )

    preview_url = f"/api/clips/{request.job_id}/{preview_name}"
    return RenderResult(
        final_video=final_video,
        exports=exports,
        preview_url=preview_url,
        edit_base=edit_base,
    )
