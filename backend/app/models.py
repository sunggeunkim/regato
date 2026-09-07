from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Literal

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
    # A Literal, not a str with a comment: this model IS the JSON schema the
    # LLM's structured output is decoded against, and a bare str leaves the
    # field open for the model to fill with a narrative "transition sentence"
    # instead of a cut style - which then fails the whole job at the render
    # stage, after every expensive stage has already run. An enum in the
    # schema makes anything but these two values impossible to generate.
    transition: Literal["cut", "crossfade"] = "crossfade"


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
    font_size: str = "large"  # small | medium | large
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
    scene_data: object | None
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
    # What analysed this job's clips. Reported even when the model has since
    # been withdrawn, because that is still the true answer, and the job whose
    # record matters most is the old one. `None` means either a job made
    # before the choice existed or a manual job, which runs no analysis.
    analysis_model: str | None
    # Language of the burned-in captions. Reported even when it has since
    # been withdrawn from the catalogue, because that is still the true
    # answer. `None` means a job made before the choice existed, which
    # captions from the transcript.
    caption_language: str | None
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
            analysis_model=getattr(job, "analysis_model", None),
            caption_language=getattr(job, "caption_language", None),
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
            scene_data=_parse_json_column(getattr(job, "scene_data", None)),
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
