import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    BigInteger,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow():
    return datetime.now(timezone.utc)


def _uuid():
    return str(uuid.uuid4())


job_tags = Table(
    "job_tags",
    Base.metadata,
    Column("job_id", String, ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", String, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    memberships: Mapped[list["TenantMembership"]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )


class TenantMembership(Base):
    __tablename__ = "tenant_memberships"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_tenant_member"),)

    tenant: Mapped["Tenant"] = relationship(back_populates="memberships")
    user: Mapped["User"] = relationship()


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    picture_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    google_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    active_tenant_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    projects: Mapped[list["Project"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    jobs: Mapped[list["JobRecord"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    tags: Mapped[list["Tag"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    sessions: Mapped[list["Session"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    active_tenant: Mapped["Tenant | None"] = relationship()


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped["User"] = relationship(back_populates="sessions")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    user: Mapped["User"] = relationship(back_populates="projects")
    tenant: Mapped["Tenant | None"] = relationship()
    jobs: Mapped[list["JobRecord"]] = relationship(back_populates="project")
    prompt_versions: Mapped[list["PromptVersion"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    audio_tracks: Mapped[list["AudioTrack"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    overlays: Mapped[list["Overlay"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_clip_duration: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_clip_duration: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_project_prompt_version"),
    )

    project: Mapped["Project"] = relationship(back_populates="prompt_versions")
    user: Mapped["User"] = relationship()
    jobs: Mapped[list["JobRecord"]] = relationship(back_populates="prompt_version")


class JobRecord(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[str | None] = mapped_column(String, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued")
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_filename: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Which video this job is about, independent of how it was submitted:
    # "youtube:{video_id}" for a link, "sha256:{hex}" for an upload. Two jobs
    # carrying the same key are about the same video. NULL means the source
    # could not be identified, including every job created before this column
    # existed; such a job takes part in nothing that is keyed on the video.
    # Indexed because the question asked of it is "which other jobs share this
    # key", over the whole table.
    source_key: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    platforms: Mapped[str] = mapped_column(String(100), nullable=False, default="instagram,youtube,tiktok")
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="ai")
    prompt_version_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("prompt_versions.id", ondelete="SET NULL"), nullable=True
    )
    manual_segments: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    scene_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption_style: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    overlay_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0)
    progress_message: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    watermark_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    story_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    title_prefix: Mapped[str | None] = mapped_column(String(200), nullable=True)
    shared_with_tenant: Mapped[bool] = mapped_column(Boolean, default=False)
    # Transcribe this video again from scratch, whatever transcripts already
    # exist for it, and replace the stored one with the result. The escape
    # hatch for an entry that is wrong in a way the cache cannot detect - a
    # truncated download, the wrong audio track. It lives on the job rather
    # than on the request so that it is visible in the record and so that
    # re-running the job forces again, which is what somebody who asked for it
    # deliberately wants.
    force_transcribe: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Which OpenAI model read this job's transcript and picked its clips.
    # NULL means a job made before the choice existed, and nothing else: every
    # job created since is written with a real name by ``create_job``. A
    # manual-mode job records none either, because it runs no analysis at all -
    # the mode is what tells those two apart. See ADR 0009.
    analysis_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Language of the burned-in on-screen text, as an ISO 639-1 code from
    # ``caption_language.CATALOGUE``. NULL means a job made before the choice
    # existed, and nothing else: every job created since is written with a
    # real code by ``create_job``. Such a job captions from the transcript.
    # See ADR 0010.
    caption_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # How long each pipeline stage took, as JSON {stage: seconds}. Written as
    # stages finish rather than at the end, so a job that fails or is cancelled
    # keeps the timings for what it did complete.
    stage_timings: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Indexed because it is how every job list is ordered. Without it the
    # database sorts the whole visible set on every page of the dashboard, and
    # that set is every job the requester has ever made.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

    user: Mapped["User"] = relationship(back_populates="jobs")
    project: Mapped["Project | None"] = relationship(back_populates="jobs")
    prompt_version: Mapped["PromptVersion | None"] = relationship(back_populates="jobs")
    clips: Mapped[list["ClipRecord"]] = relationship(back_populates="job", cascade="all, delete-orphan")
    tags: Mapped[list["Tag"]] = relationship(secondary=job_tags, back_populates="jobs")


class TranscriptRecord(Base):
    """One stored transcript of one video, reusable by any later job.

    The row is the authoritative index; the transcript JSON itself lives in
    storage at ``storage_key``, because word-level timestamps run to megabytes
    per video and keeping those out of Postgres keeps backups sane.

    An entry always holds raw, unmodified Whisper output for ``model_size``.
    That invariant is what makes it safe to share, cheap to invalidate and
    reproducible - a hand-edited transcript is a property of the job that was
    edited, never of the video, and is never written back here.
    """

    __tablename__ = "transcripts"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    # Which video this is a transcript of - a JobRecord.source_key value.
    source_key: Mapped[str] = mapped_column(String(200), nullable=False)
    # Which Whisper model produced it. In the key, so changing
    # WHISPER_MODEL_SIZE leaves old entries cold and writes new ones alongside:
    # invalidation with no purge step.
    model_size: Mapped[str] = mapped_column(String(100), nullable=False)
    # Who may reuse it: "global" for public content, or an owner scope for
    # content only its holder should be told about. See tenant_scope.
    scope: Mapped[str] = mapped_column(String(100), nullable=False)
    # Where the JSON actually went. Recorded rather than recomputed, so a later
    # change to the object-key layout cannot strand the entries already written
    # under the old one.
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    # How many segments the transcript holds. Recorded so the suspicious ones -
    # a zero-segment result from a silent or music-only video - are findable
    # later with one query rather than by reading every object.
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    language: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # What actually ran, for debugging - deliberately not part of the key. A
    # GPU outage puts the runtime on CPU, and keying on that would fork the
    # cache into a parallel universe and silently double the bill.
    device: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    compute_type: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    # Bumped on every reuse, so a future retention decision can be made from
    # data rather than guesswork. Nothing evicts anything today.
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (
        UniqueConstraint(
            "source_key", "model_size", "scope", name="uq_transcript_entry"
        ),
    )


class ClipRecord(Base):
    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    job_id: Mapped[str] = mapped_column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    # Base name of this clip's files on disk and in the object store. Recorded
    # when the clip is rendered rather than recomputed per call site: the naming
    # convention differs by mode ("clip_001" vs "story_001"), and reconstructing
    # it is how re-renders ended up writing where nothing pointed. NULL for
    # clips created before this was stored; those fall back to the derivation.
    artifact_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False)
    virality_score: Mapped[int] = mapped_column(Integer, nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    preview_url: Mapped[str] = mapped_column(Text, default="")
    # The ordered ranges of the source video this clip is assembled from, as
    # JSON [{"start": float, "end": float}, ...]. start_time/end_time remain the
    # hull across them and duration remains their sum, so for a multi-segment
    # clip duration is strictly less than end_time - start_time.
    segments: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The file name of this clip's whole video without captions - the input a
    # captioned version is burned from. Recorded by the render that wrote it, for
    # the same reason artifact_name is: the name depends on the clip's segment
    # shape, and guessing it is how captions ended up burned onto a leftover file
    # from a render with a different shape. NULL for clips rendered before this
    # was recorded.
    #
    # Every write site records "{artifact_name}_cropped.mp4" today, so in
    # practice the value carries one bit: this render wrote a whole-clip
    # uncaptioned video. The column is here to tell a recorded render from a
    # guess, not because the name varies - there is no case where it differs.
    edit_base_filename: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    job: Mapped["JobRecord"] = relationship(back_populates="clips")
    exports: Mapped[list["ClipExportRecord"]] = relationship(back_populates="clip", cascade="all, delete-orphan")

    @property
    def resolved_artifact_name(self) -> str:
        """The base name of this clip's files - the one answer every caller uses.

        Falls back to the pre-``artifact_name`` convention for clips written
        before it was recorded.
        """
        return self.artifact_name or f"clip_{self.index + 1:03d}"

    @property
    def resolved_segments(self) -> list[tuple[float, float]]:
        """The ordered ranges this clip is built from - the one answer every
        caller uses.

        Clips written before segments were stored fall back to their hull as a
        single segment, so callers never have to branch on whether a clip
        predates this.
        """
        if self.segments:
            return [
                (float(s["start"]), float(s["end"])) for s in json.loads(self.segments)
            ]
        return [(self.start_time, self.end_time)]

    @property
    def resolved_edit_base_filename(self) -> str | None:
        """The file holding this clip's whole video without captions, or ``None``
        when there is no way to know which file that is.

        A clip rendered before this was recorded falls back to the old
        ``{name}_cropped.mp4`` convention, but only when it is a single range -
        that is the one shape for which the convention was ever true. A
        multi-segment clip's crops are per-segment files, so anything sitting
        under the plain name is a leftover from a render of a different shape.
        ``None`` means "re-render this clip", never "use whatever is there".
        """
        if self.edit_base_filename:
            return self.edit_base_filename
        if len(self.resolved_segments) == 1:
            return f"{self.resolved_artifact_name}_cropped.mp4"
        return None


class ClipExportRecord(Base):
    __tablename__ = "clip_exports"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    clip_id: Mapped[str] = mapped_column(String, ForeignKey("clips.id", ondelete="CASCADE"), nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    download_url: Mapped[str] = mapped_column(Text, default="")

    clip: Mapped["ClipRecord"] = relationship(back_populates="exports")


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    color: Mapped[str] = mapped_column(String(7), default="#3b82f6")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_user_tag_name"),)

    user: Mapped["User"] = relationship(back_populates="tags")
    jobs: Mapped[list["JobRecord"]] = relationship(secondary=job_tags, back_populates="tags")


class AudioTrack(Base):
    __tablename__ = "audio_tracks"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    original_name: Mapped[str] = mapped_column(String(500), nullable=False)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    project: Mapped["Project"] = relationship(back_populates="audio_tracks")
    user: Mapped["User"] = relationship()


class Overlay(Base):
    __tablename__ = "overlays"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    overlay_type: Mapped[str] = mapped_column(String(10), nullable=False)  # intro | outro
    media_type: Mapped[str] = mapped_column(String(10), nullable=False)  # image | video
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    original_name: Mapped[str] = mapped_column(String(500), nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    project: Mapped["Project"] = relationship(back_populates="overlays")
    user: Mapped["User"] = relationship()


class JobTemplate(Base):
    __tablename__ = "job_templates"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    platforms: Mapped[str] = mapped_column(String(100), nullable=False, default="instagram,youtube,tiktok")
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="ai")
    caption_style: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    overlay_config: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_version_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("prompt_versions.id", ondelete="SET NULL"), nullable=True
    )
    min_clip_duration: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_clip_duration: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    # Remembered alongside the durations, because the picker is a form field
    # beside them and a template that forgot it would reset the choice every
    # time somebody loaded their own setup.
    analysis_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    caption_language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    project: Mapped["Project"] = relationship()
    user: Mapped["User"] = relationship()


class WebhookConfig(Base):
    __tablename__ = "webhook_configs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (UniqueConstraint("project_id", name="uq_project_webhook"),)

    project: Mapped["Project"] = relationship()
    user: Mapped["User"] = relationship()


class PipelineMetric(Base):
    __tablename__ = "pipeline_metrics"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    job_id: Mapped[str] = mapped_column(
        String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    job: Mapped["JobRecord"] = relationship()


class Watermark(Base):
    __tablename__ = "watermarks"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    original_name: Mapped[str] = mapped_column(String(500), nullable=False)
    position: Mapped[str] = mapped_column(String(20), nullable=False, default="bottom-right")
    opacity: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    project: Mapped["Project"] = relationship()
    user: Mapped["User"] = relationship()



class SocialAccount(Base):
    __tablename__ = "social_accounts"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    access_token: Mapped[str] = mapped_column(Text, nullable=False, default="")
    refresh_token: Mapped[str] = mapped_column(Text, nullable=False, default="")
    platform_user_id: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User"] = relationship()


class PromptPreset(Base):
    __tablename__ = "prompt_presets"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    user_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    is_global: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    user: Mapped["User | None"] = relationship()


class ClipPerformance(Base):
    __tablename__ = "clip_performance"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    clip_export_id: Mapped[str] = mapped_column(
        String, ForeignKey("clip_exports.id", ondelete="CASCADE"), nullable=False
    )
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    clip_export: Mapped["ClipExportRecord"] = relationship()


def _index_name(table_name: str, column_name: str) -> str:
    """The name SQLAlchemy's own ``index=True`` would give this index."""
    return f"ix_{table_name}_{column_name}"


class UploadSession(Base):
    """A video on its way to the server, before any job exists for it.

    A source video is far too large to arrive in one request - Cloudflare
    refuses a body over 100 MB at its edge - so the browser sends it in pieces
    and they are appended to one staged file at
    ``data_dir/uploads/{id}.part``. This row is what says whose that file is
    and how big it is meant to get.

    There is deliberately no ``received_bytes`` column. The staged file's own
    size is how much has landed, so that fact has exactly one copy and cannot
    drift from the bytes on disk - and a process killed mid-chunk leaves a file
    whose size is honestly whatever arrived, which is precisely what resuming
    needs to know. It also means a gigabyte upload writes to the database
    twice, not once per chunk.

    There is no status column either, because claiming an upload deletes the
    row: "already used" and "never existed" are then the same answer, which is
    also the right one to give a client that has lost track.
    """

    __tablename__ = "upload_sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[str] = mapped_column(
        String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    # What the browser called it. Becomes the job's title when none is given,
    # exactly as the filename of a single-request upload used to.
    filename: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # How large the whole video is said to be, declared up front so an upload
    # that could never be accepted is refused before a byte is sent.
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


def index_foreign_keys(metadata: MetaData) -> list[Index]:
    """Give every foreign-key column an index of its own, unless one already
    leads with it.

    PostgreSQL indexes a primary key and a unique constraint and nothing else -
    a foreign key gets no index at all. That leaves two costs, and this schema
    was paying both on every table here:

    *Reads.* A parent's children are fetched by the child's foreign key, which
    is what every ``selectinload`` in the repositories issues and what the job
    list's ``COUNT`` subquery asks once per job on the page. Unindexed, each of
    those reads the whole child table.

    *Deletes.* Every ``ON DELETE CASCADE`` and ``ON DELETE SET NULL`` here makes
    the database find the referencing rows before it can remove or blank them,
    and it finds them the same way. Deleting one job scanned all the clips and
    then, once per clip, all the exports.

    Measured on 2,000 jobs / 20,000 clips / 80,000 exports on PostgreSQL 16: a
    20-job dashboard page 13.1 ms against 4.3 ms, a job's own page 21.1 ms
    against 7.5 ms, and deleting a job 70.4 ms against 1.5 ms. The gaps widen
    with the tables, because a scan grows with the table and a lookup does not.

    The rule is applied to the metadata rather than written out column by column
    because the gap it closes is one nobody notices: a table added later would
    arrive with the same hole, and no reviewer would think to ask. A column that
    already leads an index - ``tenant_memberships.tenant_id`` under its unique
    constraint, ``job_tags.job_id`` under the primary key - is left alone, since
    a second index over the same leading column would only cost writes.
    """
    created: list[Index] = []
    for table in metadata.tables.values():
        # What already leads an index: a declared one, the primary key, and any
        # unique constraint - each of which the database backs with an index.
        # A foreign-key *constraint* is deliberately not on this list; it is the
        # very thing that gets no index of its own, and counting it would make
        # this function a no-op.
        led = {idx.expressions[0].name for idx in table.indexes if idx.expressions}
        led |= {
            constraint.columns.values()[0].name
            for constraint in table.constraints
            if isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint))
            and len(constraint.columns) > 0
        }
        for column in table.columns:
            if not column.foreign_keys or column.name in led:
                continue
            created.append(Index(_index_name(table.name, column.name), column))
            led.add(column.name)
    return created


# Applied at import time, so the indexes are part of the metadata by the time
# anything creates a table or migrates a database from it.
index_foreign_keys(Base.metadata)
