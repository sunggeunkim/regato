# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Does

Shorts Creator takes long-form video (YouTube URL or file upload) and uses AI to generate short-form clips for Instagram Reels, YouTube Shorts, and TikTok. It transcribes audio locally with Whisper, uses OpenAI to identify engaging segments, then extracts/crops/captions/exports clips.

## Development Commands

### Backend (Python/FastAPI, managed with uv)
```bash
cd backend
uv sync                                    # install dependencies
uv run uvicorn app.main:app --reload       # start dev server on :8000
```

### Frontend (React/Vite/Tailwind)
```bash
cd frontend
npm install                                # install dependencies
npm run dev                                # start dev server on :5173 (proxies /api to :8000)
npm run build                              # production build to dist/
```

### System requirement
`ffmpeg` must be installed system-wide (`sudo apt install ffmpeg`).

## Architecture

**Backend** (`backend/app/`): FastAPI application. All commands run from `backend/` directory.

- `main.py` — App entrypoint, CORS, router registration
- `config.py` — `pydantic-settings` loading from `.env` (singleton `settings`)
- `models.py` — All Pydantic models (Job, Transcript, Word, ClipSuggestion, Clip) + `JobStore` (JSON-file persistence in `data/jobs/{id}/job.json`)
- `event_bus.py` — In-process asyncio pub/sub for SSE progress events (singleton `event_bus`)
- `worker.py` — `ThreadPoolExecutor` wrapper (`run_in_thread`) for CPU-bound work

**Routes** (`backend/app/routes/`): `POST /api/jobs` (create), `GET /api/jobs/{id}` (status), `GET /api/jobs/{id}/events` (SSE stream), `GET /api/clips/{job_id}/{filename}` (download).

**Services** (`backend/app/services/`): Stateless functions, each wrapping one pipeline stage:
- `pipeline.py` — Orchestrator: chains all stages, emits progress via `event_bus`, saves job state via `JobStore`. Entry point is `run_pipeline(job_id, source)`, launched as `asyncio.create_task` from the jobs route.
- `downloader.py` — `yt-dlp` Python API
- `transcriber.py` — `ffmpeg` audio extraction → `faster-whisper` with word-level timestamps (model is a cached singleton)
- `analyzer.py` — OpenAI structured outputs (`beta.chat.completions.parse`) with `AnalysisResponse` Pydantic model
- `extractor.py` — `ffmpeg` subprocess for frame-accurate clip cutting
- `cropper.py` — OpenCV Haar cascade face detection (sampled every 30th frame) → `ffmpeg` crop+scale to 1080x1920
- `captioner.py` — Generates ASS subtitle file with `\kf` karaoke tags → `ffmpeg` burn-in
- `exporter.py` — Platform-specific ffmpeg encoding presets (bitrate/audio/fps differ per platform)

**Frontend** (`frontend/src/`): React 19 + Vite + Tailwind v4. Single-page app.
- `api.js` — Fetch wrappers + `EventSource` subscription
- `hooks/useSSE.js` — React hook managing SSE connection state
- Components: `UploadForm` → `JobProgress` (during processing) → `ClipList`/`ClipCard`/`VideoPreview` (results)

## Key Patterns

- **No database**: Jobs persist as JSON files in `data/jobs/{job_id}/job.json`. The `JobStore` class handles read/write.
- **No Celery**: Pipeline runs as `asyncio.create_task`. CPU-bound work (ffmpeg, whisper) runs in `ThreadPoolExecutor` via `run_in_thread()` to avoid blocking the event loop.
- **SSE for progress**: `event_bus.py` is an in-process pub/sub. The pipeline publishes events; the `/api/jobs/{id}/events` SSE endpoint subscribes and streams them to the browser.
- **All video processing uses ffmpeg subprocess calls** (not MoviePy). Each service constructs and runs an ffmpeg command.
- **Whisper model is a module-level singleton** in `transcriber.py` — loaded once on first use.

## Testing

Always run tests after implementing features or fixing bugs. If any tests fail, fix them before considering the work complete.

```bash
cd backend
uv run pytest tests/ -v                   # run all backend tests
```

## Environment Variables

Configured via `.env` file in `backend/` directory (see `.env.example` at project root). Key vars:
- `OPENAI_API_KEY` (required)
- `OPENAI_MODEL` (default: `gpt-4o-mini`)
- `WHISPER_MODEL_SIZE` (default: `base`)
- `WHISPER_DEVICE` (default: `cpu`, or `cuda`)
- `DATA_DIR` (default: `./data`)
