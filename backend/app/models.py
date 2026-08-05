from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    TRANSCRIBING = "transcribing"
    ANALYZING = "analyzing"
    EXTRACTING = "extracting"
    CROPPING = "cropping"
    CAPTIONING = "captioning"
    EXPORTING = "exporting"
    COMPLETE = "complete"
    FAILED = "failed"


class Word(BaseModel):
    start: float
    end: float
    text: str
    probability: float = 0.0


class TranscriptSegment(BaseModel):
    start: float
    end: float
    text: str
    words: list[Word]


class Transcript(BaseModel):
    segments: list[TranscriptSegment]
    language: str
    duration: float

    def get_words_in_range(self, start: float, end: float) -> list[Word]:
        """Get words within a time range, with times relative to clip start."""
        words = []
        for seg in self.segments:
            for w in seg.words:
                if w.start >= start and w.end <= end:
                    words.append(
                        Word(
                            start=w.start - start,
                            end=w.end - start,
                            text=w.text,
                            probability=w.probability,
                        )
                    )
        return words

    def as_text_with_timestamps(self) -> str:
        """Format transcript for LLM consumption."""
        lines = []
        for seg in self.segments:
            lines.append(f"[{seg.start:.1f}s - {seg.end:.1f}s] {seg.text}")
        return "\n".join(lines)


class ClipSuggestion(BaseModel):
    start_time: float
    end_time: float
    title: str
    description: str
    virality_score: int = Field(ge=1, le=10)
    reasoning: str


class StorySegment(BaseModel):
    start_time: float
    end_time: float
    description: str = ""


class StorySuggestion(BaseModel):
    segments: list[StorySegment]
    title: str
    description: str
    narrative_arc: str
    virality_score: int = Field(ge=1, le=10)
    reasoning: str
    transition: str = "crossfade"  # "cut" or "crossfade"


class StoryAnalysisResponse(BaseModel):
    stories: list[StorySuggestion]


class Platform(str, Enum):
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"
    TIKTOK = "tiktok"


class ClipExport(BaseModel):
    platform: Platform
    filename: str
    file_size_bytes: int = 0
    download_url: str = ""


class Clip(BaseModel):
    index: int
    title: str
    description: str
    start_time: float
    end_time: float
    duration: float
    virality_score: int
    reasoning: str
    exports: list[ClipExport] = []
    preview_url: str = ""


class CaptionStyle(BaseModel):
    font_family: str = "auto"
    font_size: str = "medium"  # small | medium | large
    font_color: str = "#FFFFFF"
    outline_style: str = "both"  # none | outline | shadow | both
    position: str = "bottom"  # top | center | bottom | custom
    position_offset_px: int | None = None  # used when position == "custom"; px from bottom
    animation: str = "karaoke"  # karaoke | pop | none


class AudioConfig(BaseModel):
    audio_track_id: str
    volume: float = 0.15
    fade_in_seconds: float = 1.0
    fade_out_seconds: float = 1.0


class OverlayConfig(BaseModel):
    intro_overlay_id: str | None = None
    intro_duration: float = 2.0
    outro_overlay_id: str | None = None
    outro_duration: float = 3.0


class JobCreate(BaseModel):
    youtube_url: str | None = None


class Job(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: JobStatus = JobStatus.QUEUED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_type: str = ""
    source_url: str | None = None
    source_filename: str | None = None
    progress_percent: int = 0
    progress_message: str = ""
    error: str | None = None
    clips: list[Clip] = []


class JobStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir / "jobs"

    def save(self, job: Job):
        job_dir = self.data_dir / job.id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "job.json").write_text(job.model_dump_json(indent=2))

    def load(self, job_id: str) -> Job | None:
        path = self.data_dir / job_id / "job.json"
        if not path.exists():
            return None
        return Job.model_validate_json(path.read_text())

    def list_jobs(self) -> list[Job]:
        jobs = []
        if not self.data_dir.exists():
            return jobs
        for d in sorted(self.data_dir.iterdir(), reverse=True):
            if d.is_dir() and (d / "job.json").exists():
                jobs.append(Job.model_validate_json((d / "job.json").read_text()))
        return jobs


# ---------------------------------------------------------------------------
# ORM -> wire response schemas
#
# The single home for the JSON shape of a Job / Clip returned by the API. The
# from_record classmethods own the ORM->wire transforms (TEXT-column JSON parsing,
# comma-split platforms, nested relations, sorted clips). Timestamps are stored as
# pre-formatted isoformat strings so output is identical regardless of serializer.
# ---------------------------------------------------------------------------

def _parse_json_column(value: str | None):
    return json.loads(value) if value else None


class ClipSegmentOut(BaseModel):
    start: float
    end: float


class ClipExportOut(BaseModel):
    platform: str
    filename: str
    file_size_bytes: int
    download_url: str

    @classmethod
    def from_record(cls, export) -> "ClipExportOut":
        return cls(
            platform=export.platform,
            filename=export.filename,
            file_size_bytes=export.file_size_bytes,
            download_url=export.download_url,
        )


def poster_url_for(clip) -> str:
    """Where a card fetches this clip's poster still.

    The one place the answer is composed, because a clip is put on the wire by
    two payloads - a job's own page and the clip library - and a poster missing
    from one of them is a page of cards loading whole videos to draw thumbnails.
    """
    return clip.poster_url or f"/api/clips/{clip.id}/poster"


def clean_url_for(clip) -> str | None:
    """Where a card plays this clip's own clean render - its whole video,
    cropped, with no captions and no decoration - or ``None`` when there is no
    way to know which file that is.

    Composed here for the same reason as the poster beside it: a clip reaches
    the browser through two payloads, and a card that has to guess this name
    from the clip's index guesses wrong for a clip that was split or renamed.

    It is also the answer to whether the poster fits what the card is showing.
    The poster is a still of this exact file, so a card can compare the video it
    is about to play against this name: the same file means the still stands in
    for it, and anything else - a saved version's own render, the captioned view
    - means it does not.
    """
    name = clip.resolved_edit_base_filename
    return f"/api/clips/{clip.job_id}/{name}" if name else None


class ClipOut(BaseModel):
    id: str
    index: int
    title: str
    description: str
    start_time: float
    end_time: float
    duration: float
    virality_score: int
    reasoning: str
    preview_url: str
    # Where the card gets the still it draws instead of loading the video. A
    # clip the render cut one for names that file; a clip rendered before
    # posters existed names the endpoint that cuts it on the first ask, which
    # then records the file here and is never reached for that clip again. Only
    # a clip with no video to cut from answers 404, and that clip's clean view
    # will not play either, so there is no first frame being given up.
    poster_url: str | None = None
    # The clip's own clean render, which is both the video the card opens on and
    # the file the poster above is a still of. ``None`` for a clip that does not
    # record which file holds its whole video - the same clip whose poster
    # cannot be cut either.
    clean_url: str | None = None
    segments: list[ClipSegmentOut] = []
    exports: list[ClipExportOut] = []

    @classmethod
    def from_record(cls, clip) -> "ClipOut":
        return cls(
            segments=[
                ClipSegmentOut(start=s, end=e) for s, e in clip.resolved_segments
            ],
            id=clip.id,
            index=clip.index,
            title=clip.title,
            description=clip.description,
            start_time=clip.start_time,
            end_time=clip.end_time,
            duration=clip.duration,
            virality_score=clip.virality_score,
            reasoning=clip.reasoning,
            preview_url=clip.preview_url,
            poster_url=poster_url_for(clip),
            clean_url=clean_url_for(clip),
            exports=[ClipExportOut.from_record(e) for e in clip.exports],
        )


class JobOut(BaseModel):
    id: str
    title: str | None
    status: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    created_by: dict | None
    source_type: str
    source_url: str | None
    source_filename: str | None
    progress_percent: int
    progress_message: str | None
    error: str | None
    platforms: list[str]
    mode: str
    prompt_version: dict | None
    manual_segments: object | None
    user_prompt: str | None
    # How many scenes were detected, not the scenes themselves. A job's page
    # says "(N detected)" next to a button, and the picker behind that button
    # fetches the scenes from ``GET /api/jobs/{id}/scenes`` when it opens. The
    # array used to ride along on every load of the page - 130 KB of it on a
    # detected hour of video, parsed out of a TEXT column, walked by the
    # response encoder and sent, for one integer that the page then reads and
    # the picker fetches again anyway.
    scene_count: int
    caption_style: object | None
    audio_config: object | None
    overlay_config: object | None
    story_config: object | None
    title_prefix: str | None
    shared_with_tenant: bool
    # Reported because the flag outlives the run it was asked for: plain retry
    # re-runs the same job, and somebody about to press it should be able to
    # see that this job transcribes again rather than reusing what it has.
    force_transcribe: bool
    stage_timings: dict[str, float]
    project: dict | None
    tags: list[dict]
    clips: list[ClipOut]

    @classmethod
    def from_record(cls, job) -> "JobOut":
        return cls(
            id=job.id,
            title=job.title,
            status=job.status,
            created_at=job.created_at.isoformat(),
            started_at=job.started_at.isoformat() if job.started_at else None,
            finished_at=job.finished_at.isoformat() if job.finished_at else None,
            created_by=(
                {"id": job.user.id, "name": job.user.name, "email": job.user.email}
                if job.user else None
            ),
            source_type=job.source_type,
            source_url=job.source_url,
            source_filename=job.source_filename,
            progress_percent=job.progress_percent,
            progress_message=job.progress_message,
            error=job.error,
            platforms=job.platforms.split(",") if job.platforms else [],
            mode=getattr(job, "mode", None) or "ai",
            prompt_version=(
                {
                    "id": job.prompt_version.id,
                    "version": job.prompt_version.version,
                    "min_clip_duration": job.prompt_version.min_clip_duration,
                    "max_clip_duration": job.prompt_version.max_clip_duration,
                }
                if getattr(job, "prompt_version", None) else None
            ),
            stage_timings=_parse_json_column(getattr(job, "stage_timings", None)) or {},
            manual_segments=_parse_json_column(getattr(job, "manual_segments", None)),
            user_prompt=getattr(job, "user_prompt", None),
            scene_count=len(_parse_json_column(getattr(job, "scene_data", None)) or []),
            caption_style=_parse_json_column(getattr(job, "caption_style", None)),
            audio_config=_parse_json_column(getattr(job, "audio_config", None)),
            overlay_config=_parse_json_column(getattr(job, "overlay_config", None)),
            story_config=_parse_json_column(getattr(job, "story_config", None)),
            title_prefix=getattr(job, "title_prefix", None),
            shared_with_tenant=getattr(job, "shared_with_tenant", False),
            force_transcribe=bool(getattr(job, "force_transcribe", False)),
            project=(
                {"id": job.project.id, "name": job.project.name} if job.project else None
            ),
            tags=[{"id": t.id, "name": t.name, "color": t.color} for t in job.tags],
            clips=[ClipOut.from_record(c) for c in sorted(job.clips, key=lambda x: x.index)],
        )


class JobSummaryOut(BaseModel):
    """A job as it appears in a list of jobs, which is not the same thing as a
    job as it appears on its own page.

    A list card shows a title, a status, when it ran, who ran it, its project
    and tags, and how many clips came out. Everything else a job carries - its
    scene data, its stage timings, the settings it was launched with, and above
    all its clips with their exports - is detail, and shipping it multiplies by
    the page size. Measured on a full page of twenty jobs with eight clips and
    four exports each: 228 KB of JSON in 67 ms against 9.7 KB in 30 ms, and with
    scene data on those jobs (400 scenes apiece) 2.9 MB in 290 ms against 9.7 KB
    in 16 ms. The dashboard read one number per job out of all of it.

    The clips are counted in SQL instead, so the count costs one integer rather
    than every finished clip's record. See ``job_repository.JobListing``.
    """

    id: str
    title: str | None
    status: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    created_by: dict | None
    source_type: str
    source_url: str | None
    source_filename: str | None
    progress_percent: int
    progress_message: str | None
    error: str | None
    platforms: list[str]
    mode: str
    user_prompt: str | None
    title_prefix: str | None
    shared_with_tenant: bool
    project: dict | None
    tags: list[dict]
    clip_count: int

    @classmethod
    def from_listing(cls, listing) -> "JobSummaryOut":
        job = listing.job
        return cls(
            id=job.id,
            title=job.title,
            status=job.status,
            created_at=job.created_at.isoformat(),
            started_at=job.started_at.isoformat() if job.started_at else None,
            finished_at=job.finished_at.isoformat() if job.finished_at else None,
            created_by=(
                {"id": job.user.id, "name": job.user.name, "email": job.user.email}
                if job.user else None
            ),
            source_type=job.source_type,
            source_url=job.source_url,
            source_filename=job.source_filename,
            progress_percent=job.progress_percent,
            progress_message=job.progress_message,
            error=job.error,
            platforms=job.platforms.split(",") if job.platforms else [],
            mode=job.mode or "ai",
            user_prompt=job.user_prompt,
            title_prefix=job.title_prefix,
            shared_with_tenant=bool(job.shared_with_tenant),
            project=(
                {"id": job.project.id, "name": job.project.name} if job.project else None
            ),
            tags=[{"id": t.id, "name": t.name, "color": t.color} for t in job.tags],
            clip_count=listing.clip_count,
        )
