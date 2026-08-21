# Backend

The backend is a single FastAPI process that does everything: serves the API, authenticates users, and runs the whole video pipeline as background asyncio tasks inside itself.
Source lives in `backend/app/`; the production image is `ghcr.io/sunggeunkim/regato-backend`.

## Stack

- Python 3.11, dependencies managed with uv (`pyproject.toml` + `uv.lock`, installed with `uv sync --frozen`).
- FastAPI on uvicorn, async end to end.
- Async SQLAlchemy against Postgres (SQLite in tests); see [database.md](database.md).
- ffmpeg as a subprocess for all video work (never MoviePy), faster-whisper for transcription, PySceneDetect for scene detection, OpenCV for face detection, yt-dlp for downloads.
- Authlib for Google OAuth.

## The container

`backend/Dockerfile` builds on `python:3.11-slim` and installs three system packages: `ffmpeg` (every video operation shells out to it), `curl` (the health check), and `fonts-noto-cjk` (caption burn-in must be able to set Korean text).
The app listens on :8000 and exposes `GET /api/health` as the liveness probe, used by the Docker healthcheck, the compose dependency ordering, and the deploy verification.
`DATA_DIR=/app/data` points working files at the `appdata` volume; a second volume caches the downloaded Whisper model (see [production-host.md](production-host.md)).

## Process model: one process, three kinds of work

There is no Celery, no queue service, and no worker fleet.
The one process runs three kinds of work, and keeping them from starving each other is most of the backend's design:

**The event loop** serves requests and streams.
Nothing blocking is allowed on it: every file transfer, JSON parse of a large document, ffprobe, and upload write happens in a thread (`storage.py`, `json_io.py`, `upload_io.py` are the seams, each with an AST-walking test that fails any route which bypasses them).

**The CPU pool** (`worker.run_in_thread`) has four slots and represents this machine's own capacity: ffmpeg encodes, scene detection, face detection.
A fifth encode queueing behind four running ones is the intended behavior.

**The remote pool** (`worker.run_remote_in_thread`, backed by `asyncio.to_thread`) is for calls that do no work here: OpenAI analyses, yt-dlp downloads and probes, translation, TTS.
These grow with demand, because a wait must never occupy one of the four CPU slots.

The GPU is a fourth resource with its own asyncio lock: one Whisper transcription at a time, and a job waiting its turn holds no thread pool slot (see [gpu-transcription.md](gpu-transcription.md)).

## The pipeline

`services/pipeline.py` orchestrates a job as a fold over `Stage` objects, launched with `asyncio.create_task` from the route that starts it.
Stages: download (yt-dlp or the uploaded file), transcribe (Whisper), analyze (OpenAI picks segments), then per-clip render through `clip_renderer.py` (cut and crop to 9:16 with face tracking, caption burn-in, optional merge/audio/overlays, per-platform export).
All three modes (standard, story, manual) share one per-clip path.

Progress flows through `event_bus.py`, an in-process asyncio pub/sub, out to the browser as SSE on `GET /api/jobs/{id}/events`, and is also written to the job record so a page refresh recovers state.
Because the pipeline outlives the request that started it, routes pass the session factory in explicitly (`get_session_maker`) and the run opens its own DB sessions.

Two single-flight mechanisms deduplicate concurrent work on the same video: `source_download.one_download` (one yt-dlp fetch however many jobs ask, waiters take a copy) and `transcript_cache.one_transcription` (one Whisper run per video/model/audience, waiters get the result).
Both are in-process registries built on `services/single_flight.py`.

On startup, `main.py` marks every job still in a live status as failed (`fail_stranded_jobs`): the process just booted, so nothing can actually be running, and retry rescues them.

## Startup sequence

`main.py`'s lifespan does, in order: ensure data directories exist, `create_all` for missing tables, a long list of raw `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements (the migration story; there is no Alembic), `create_missing_indexes` from the model metadata, admin promotion for `ADMIN_EMAIL` (`seed.py`), stranded-job cleanup, and a sweep of leftover `audio.wav` files from before transcription went streaming.

## Auth and multi-tenancy

Google OAuth via Authlib; sessions are rows in the `sessions` table delivered as a `session_id` cookie through Starlette's `SessionMiddleware`.
Three dependency levels: `get_current_user`, `require_approved`, `require_admin`; new users start `pending` until an admin approves them.
Users belong to tenants (workspaces) with roles; projects and jobs are tenant-scoped.
All visibility and access rules live in one module, `tenant_scope.py`, and the auth check is deliberately one statement for the common case, because it runs before every handler on every poster, thumbnail and range request.

## Performance architecture

The backend has been systematically tuned around one shape: a page is not one request but a fan-out of twenty-odd concurrent ones.
The patterns that fall out of that (purpose-shaped fetches instead of whole-graph loads, streaming responses releasing their DB connection, HTTP revalidation with 304s, batch endpoints, bounded concurrency per page) are documented exhaustively in `CLAUDE.md`, each with the test that pins it.
This file does not repeat that catalogue; the operational summary is that most guarantees are enforced by AST-walking tests over the route modules, so violating a seam fails the suite rather than surfacing in production.

## Configuration

`config.py` loads settings from `backend/.env` via pydantic-settings into a `settings` singleton.
Required in production: `OPENAI_API_KEY`, `DATABASE_URL`, `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`, `SESSION_SECRET_KEY`, `ADMIN_EMAIL`, and the `S3_*` block when `STORAGE_BACKEND=s3`.
Notable optionals: `WHISPER_*` (see [gpu-transcription.md](gpu-transcription.md)), `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` (see [database.md](database.md)), `FFMPEG_HWACCEL` (`auto` probes for NVENC and falls back to libx264), `UPLOAD_MAX_SIZE_MB`, `CORS_ORIGINS`, and `YTDLP_COOKIES_*` for age-gated or rate-limited YouTube fetches.
In production the `.env` lives at `/opt/regato/.env` on the LXC and is never touched by CI.
