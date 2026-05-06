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
