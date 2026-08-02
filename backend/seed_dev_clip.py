"""Seed a local walkthrough: one job with a real source video, one story clip
made of three segments, and one ordinary single-segment clip to compare against.

There is no other way to see the multi-segment clip editor work, short of
running a real transcription and analysis over a real video. Someone changing
that editor needs a multi-segment clip in front of them, so this exists.

    REGATO_DEV_SEED=yes-wipe-my-local-database uv run python seed_dev_clip.py

It EMPTIES every table it touches first, so it refuses to run unless that
variable is set and the database is on this machine. Prints a session cookie to
paste into the browser as `session_id`.
"""

import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import delete

from app.config import settings
from app.database import AsyncSessionLocal
from app.db_models import (
    ClipRecord,
    JobRecord,
    Project,
    Session,
    Tenant,
    TenantMembership,
    User,
)

JOB_ID = "dev-job-1"
SEGMENTS = [(10.0, 20.0), (50.0, 65.0), (100.0, 110.0)]
WORDS = [
    "so", "here", "is", "the", "thing", "nobody", "tells", "you", "about",
    "shipping", "software", "the", "hard", "part", "was", "never", "the",
    "typing", "it", "was", "deciding", "what", "the", "thing", "should",
    "even", "do", "and", "that", "is", "the", "whole", "job", "really",
]


def make_source_video(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "testsrc=size=1280x720:rate=25:duration=180",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=180",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-movflags", "+faststart", str(path),
        ],
        check=True,
        capture_output=True,
    )


def make_clip_video(path, seconds):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"testsrc=size=1080x1920:rate=25:duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(path),
        ],
        check=True,
        capture_output=True,
    )


def make_transcript(path):
    """Words spread across the whole video, so every segment has speech in it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    words = []
    t = 5.0
    for i in range(120):
        text = WORDS[i % len(WORDS)]
        words.append({"text": text, "start": round(t, 2), "end": round(t + 0.5, 2)})
        t += 1.0
    path.write_text(
        json.dumps(
            {
                "language": "en",
                "duration": 180.0,
                "segments": [{"start": 0.0, "end": 180.0, "text": " ".join(WORDS), "words": words}],
            }
        )
    )


LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


def refuse_unless_clearly_a_dev_machine():
    """Two locks, because this script's first act is to empty the tables.

    The variable proves somebody meant to run it. The host check catches the
    case where they meant it but the .env is still pointed at staging.
    """
    if os.environ.get("REGATO_DEV_SEED") != "yes-wipe-my-local-database":
        sys.exit(
            "Refusing to run: this wipes every table it touches.\n"
            "Set REGATO_DEV_SEED=yes-wipe-my-local-database if that is what you want."
        )
    # Everything after the last "@" is host/port/database; a URL with no
    # credentials has no "@" at all, and rsplit leaves it whole either way. The
    # "//" is what makes urlsplit read it as a network location rather than a path.
    target = settings.database_url.split("://", 1)[-1].rsplit("@", 1)[-1]
    host = urlsplit(f"//{target}").hostname
    if host not in LOCAL_HOSTS:
        sys.exit(f"Refusing to run: the database is at {host!r}, which is not this machine.")


async def main():
    refuse_unless_clearly_a_dev_machine()
    settings.ensure_dirs()
    job_dir = settings.data_dir / "jobs" / JOB_ID
    make_source_video(job_dir / "source.mp4")
    make_transcript(job_dir / "transcript.json")
    make_clip_video(job_dir / "clips" / "story_001_captioned.mp4", 35)
    make_clip_video(job_dir / "clips" / "clip_002_captioned.mp4", 12)

    async with AsyncSessionLocal() as db:
        for model in (Session, ClipRecord, JobRecord, TenantMembership, Project, Tenant, User):
            await db.execute(delete(model))
        await db.commit()

        tenant = Tenant(id="dev-tenant", name="Dev Workspace")
        db.add(tenant)
        await db.flush()

        user = User(
            id="dev-user", email="dev@example.com", name="Dev User", google_id="dev-google-id",
            role="admin", active_tenant_id=tenant.id,
        )
        db.add(user)
        await db.flush()
        db.add(TenantMembership(tenant_id=tenant.id, user_id=user.id, role="owner"))

        token = uuid.uuid4().hex
        db.add(Session(
            id=token, user_id=user.id,
            expires_at=datetime.utcnow() + timedelta(days=7),
        ))

        project = Project(id="dev-proj", user_id=user.id, tenant_id=tenant.id, name="Walkthrough")
        db.add(project)
        await db.flush()

        db.add(JobRecord(
            id=JOB_ID, user_id=user.id, project_id=project.id,
            source_type="upload", status="complete", platforms="instagram,youtube",
            mode="story", title="Dev walkthrough video",
        ))
        await db.flush()

        db.add(ClipRecord(
            id="dev-clip-story", job_id=JOB_ID, index=0, artifact_name="story_001",
            title="Three moments", description="A story clip built from three parts",
            start_time=min(s for s, _ in SEGMENTS),
            end_time=max(e for _, e in SEGMENTS),
            duration=sum(e - s for s, e in SEGMENTS),
            virality_score=8,
            segments=json.dumps([{"start": s, "end": e} for s, e in SEGMENTS]),
            preview_url=f"/api/clips/{JOB_ID}/story_001_captioned.mp4",
        ))
        db.add(ClipRecord(
            id="dev-clip-plain", job_id=JOB_ID, index=1, artifact_name="clip_002",
            title="One plain range", description="An ordinary single-range clip",
            start_time=30.0, end_time=42.0, duration=12.0, virality_score=6,
            preview_url=f"/api/clips/{JOB_ID}/clip_002_captioned.mp4",
        ))
        await db.commit()

    print(f"SESSION_COOKIE={token}")
    print(f"JOB_URL=http://localhost:5173/jobs/{JOB_ID}")


asyncio.run(main())
