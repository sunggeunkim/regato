import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.database import AsyncSessionLocal, Base, engine
from app.routes import (
    admin, auth, audio, clip_library, clips, health, jobs,
    notifications, overlays, projects, prompts, social, tags, templates, tenants,
    tts, watermarks,
)
from app.seed import ensure_admin


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Add columns if missing (for existing PostgreSQL databases)
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS title VARCHAR(500)"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS platforms VARCHAR(100) NOT NULL DEFAULT 'instagram,youtube,tiktok'"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'ai'"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS prompt_version_id VARCHAR REFERENCES prompt_versions(id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS manual_segments TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS caption_style TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS audio_config TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS overlay_config TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS scheduled_at TIMESTAMP WITH TIME ZONE"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS priority INTEGER DEFAULT 0"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS watermark_config TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE clips ADD COLUMN IF NOT EXISTS artifact_name VARCHAR(100)"
        ))
        await conn.execute(text(
            "ALTER TABLE clips ADD COLUMN IF NOT EXISTS segments TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE clips ADD COLUMN IF NOT EXISTS edit_base_filename VARCHAR(200)"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS stage_timings TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS active_tenant_id VARCHAR REFERENCES tenants(id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS tenant_id VARCHAR REFERENCES tenants(id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS shared_with_tenant BOOLEAN DEFAULT false"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS user_prompt TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS scene_data TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE prompt_versions ADD COLUMN IF NOT EXISTS user_prompt TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS started_at TIMESTAMP WITH TIME ZONE"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS finished_at TIMESTAMP WITH TIME ZONE"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS story_config TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS title_prefix VARCHAR(200)"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS source_key VARCHAR(200)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_jobs_source_key ON jobs (source_key)"
        ))
        await conn.execute(text(
            "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS force_transcribe "
            "BOOLEAN NOT NULL DEFAULT false"
        ))
    async with AsyncSessionLocal() as db:
        await ensure_admin(db)
        stranded = await fail_stranded_jobs(db)
        await db.commit()
        if stranded:
            logger.info(
                "Marked %d job(s) as failed after a restart interrupted them",
                stranded,
            )
    yield


app = FastAPI(title="RegaMoment", lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret_key,
    same_site="none" if settings.session_cookie_secure else "lax",
    https_only=settings.session_cookie_secure,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(jobs.router, prefix="/api")
app.include_router(clips.router, prefix="/api")
app.include_router(clip_library.router, prefix="/api")
app.include_router(projects.router, prefix="/api")
app.include_router(prompts.router, prefix="/api")
app.include_router(tags.router, prefix="/api")
app.include_router(audio.router, prefix="/api")
app.include_router(overlays.router, prefix="/api")
app.include_router(templates.router, prefix="/api")
app.include_router(notifications.router, prefix="/api")
app.include_router(watermarks.router, prefix="/api")
app.include_router(tenants.router, prefix="/api")
app.include_router(social.router, prefix="/api")
app.include_router(tts.router, prefix="/api")


LIVE_JOB_STATUSES = (
    "queued", "downloading", "waiting_for_gpu", "transcribing", "analyzing",
    "extracting", "cropping", "captioning", "exporting", "merging",
)


async def fail_stranded_jobs(db) -> int:
    """Mark jobs left mid-run by a restart as failed.

    Nothing can be running when the process has only just started, so a job in
    a live status is a leftover from a run that died with the previous process.
    Left alone it looks busy forever, and nothing ever moves it.

    Finished like any other terminal transition: with a finish time, and with
    the mid-run progress cleared, so the job does not sit there showing no
    elapsed time beside a message reading "Transcribing...".
    """
    from sqlalchemy import select

    from app.db_models import JobRecord

    result = await db.execute(
        select(JobRecord).where(JobRecord.status.in_(LIVE_JOB_STATUSES))
    )
    stranded = result.scalars().all()
    now = datetime.now(timezone.utc)
    for job in stranded:
        job.status = "failed"
        job.error = "Interrupted by a server restart. Retry to run it again."
        job.finished_at = now
        job.progress_percent = 0
        job.progress_message = ""
    await db.flush()
    return len(stranded)
