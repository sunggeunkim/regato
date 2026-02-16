# Regato

Turn long-form videos into viral short-form clips for Instagram Reels, YouTube Shorts, and TikTok — powered by AI.

Paste a YouTube URL (or upload a video file), and the app automatically:

1. Transcribes the audio with word-level timestamps (local Whisper)
2. Uses an LLM to identify the most engaging 15–60 second segments
3. Extracts clips, crops to vertical 9:16 with face detection
4. Burns in animated word-by-word captions
5. Exports optimized files for each platform

## Prerequisites

- Python 3.11+
- Node.js 20+
- [uv](https://docs.astral.sh/uv/) (Python package manager)
- PostgreSQL
- ffmpeg (`sudo apt install ffmpeg`)
- An [OpenAI API key](https://platform.openai.com/api-keys)

### Installing uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Installing Node.js & npm

```bash
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
```

### Setting up PostgreSQL

```bash
sudo apt install -y postgresql
sudo service postgresql start
sudo -u postgres createuser -s shorts
sudo -u postgres psql -c "ALTER USER shorts PASSWORD 'shorts';"
sudo -u postgres createdb -O shorts shorts_creator
```

## Quick Start

```bash
# 1. Clone and configure
git clone <repo-url> && cd regato
cp .env.example backend/.env
# Edit backend/.env and set OPENAI_API_KEY

# 2. Install dependencies
cd backend && uv sync && cd ..
cd frontend && npm install && cd ..

# 3. Start backend (terminal 1)
cd backend
uv run uvicorn app.main:app --reload

# 4. Start frontend (terminal 2)
cd frontend
npm run dev
```

Open **http://localhost:5173** and paste a YouTube URL to get started.

## How It Works

```
YouTube URL / File Upload
  → Download (yt-dlp)
  → Transcribe (faster-whisper, local)
  → Analyze (OpenAI → picks 3-5 best segments)
  → Extract (ffmpeg, frame-accurate)
  → Crop to 9:16 (OpenCV face detection + ffmpeg)
  → Caption (ASS subtitles with word-level timing + ffmpeg burn-in)
  → Export (platform-specific encoding)
  → Preview & Download in browser
```

Real-time progress is streamed to the browser via Server-Sent Events.

## Configuration

All settings are in `backend/.env` (see [.env.example](.env.example)):

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENAI_API_KEY` | — | **Required.** Your OpenAI API key |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model used for segment analysis |
| `WHISPER_MODEL_SIZE` | `base` | Whisper model: `tiny`, `base`, `small`, `medium`, `large-v3` |
| `WHISPER_DEVICE` | `cpu` | `cpu` or `cuda` (GPU) |
| `WHISPER_COMPUTE_TYPE` | `int8` | `int8`, `float16`, or `float32` |
| `DATA_DIR` | `./data` | Where uploads and generated clips are stored |
| `STORAGE_BACKEND` | `local` | `local` or `s3` (enables Cloudflare R2 / S3 uploads) |
| `S3_BUCKET` | — | R2/S3 bucket name (required when `STORAGE_BACKEND=s3`) |
| `S3_REGION` | `us-east-1` | Bucket region (`auto` for Cloudflare R2) |
| `S3_ACCESS_KEY` | — | R2/S3 access key ID |
| `S3_SECRET_KEY` | — | R2/S3 secret access key |
| `S3_ENDPOINT_URL` | — | Custom endpoint for R2: `https://<account_id>.r2.cloudflarestorage.com` |

Larger Whisper models are more accurate but slower. `base` is a good default; use `small` or `medium` for better results if you have the hardware.

### Cloud Storage (Cloudflare R2)

By default, all files are stored on the local filesystem under `DATA_DIR`. For production deployments, set `STORAGE_BACKEND=s3` to persist files to Cloudflare R2 (or any S3-compatible storage). Local disk is still used as a processing cache since ffmpeg requires local file paths — files are uploaded to R2 after each pipeline stage and downloaded on-demand when needed. When `STORAGE_BACKEND=local`, all R2 operations are no-ops with zero overhead.

## Platform Export Specs

| Platform | Resolution | Video Bitrate | Audio | Max Duration |
|----------|-----------|---------------|-------|-------------|
| Instagram Reels | 1080x1920 | 3.5 Mbps | AAC 128k | 90s |
| YouTube Shorts | 1080x1920 | 8 Mbps | AAC 192k | 60s |
| TikTok | 1080x1920 | 4 Mbps | AAC 128k | 60s |

## Tech Stack

- **Backend:** Python, FastAPI, faster-whisper, OpenAI SDK, OpenCV, ffmpeg
- **Storage:** Local filesystem or Cloudflare R2 / S3-compatible (via boto3)
- **Frontend:** React 19, Vite, Tailwind CSS v4
- **Package management:** uv (Python), npm (frontend)

## License

MIT
