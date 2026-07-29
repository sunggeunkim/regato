# RegaMoment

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

### Korean/CJK Font Support (Optional)

For proper rendering of Korean, Chinese, or Japanese characters in captions, install CJK fonts:

```bash
sudo apt install -y fonts-noto-cjk fonts-nanum
```

Without these fonts, non-Latin characters may appear as squares (□□□). The app automatically detects and uses available Korean fonts. To verify installation:

```bash
fc-list :lang=ko -f "%{family}\n"
```

## Quick Start

```bash
# 1. Clone and configure
git clone <repo-url> && cd regamoment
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

## Local development

For day-to-day work, run both servers with a single command:

```bash
./start.sh
```

This launches the backend on `:8000` and the frontend on `:5173`, wires up
hot reload for both, and shuts them both down on Ctrl+C.

### Pointing local at separate infra (recommended)

`backend/.env` typically points at production (TrueNAS Postgres + Garage S3),
which means running `./start.sh` as-is would read and write production data.
To isolate local work, layer overrides on top via `backend/.env.local`:

```bash
cp backend/.env.local.example backend/.env.local
$EDITOR backend/.env.local
```

The example file lists the three keys you typically separate:

| Override        | Why                                                              |
|-----------------|------------------------------------------------------------------|
| `DATABASE_URL`  | Point at a separate dev database (e.g. `regato_dev`)             |
| `S3_BUCKET`     | Point at a separate dev bucket (e.g. `regato-dev`)               |
| `DATA_DIR`      | Local filesystem path so jobs don't write into prod's data dir   |

Everything else — `OPENAI_API_KEY`, `GOOGLE_CLIENT_ID/SECRET`,
`SESSION_SECRET_KEY`, `ADMIN_EMAIL`, Whisper/OpenAI tuning — is inherited
from `backend/.env`. Add overrides for any of those only if you want them
to differ locally.

**How it works:** `start.sh` sources `.env.local` with `set -a` so each key
becomes a process env var. pydantic-settings reads env vars at higher
priority than `.env`, so no code changes are needed — and `backend/.env`
stays untouched as the prod reference.

### One-time prerequisites for a separate dev stack

- Create the dev database on TrueNAS Postgres (`CREATE DATABASE regato_dev;`).
- Create the dev bucket on Garage (`garage bucket create regato-dev`, then
  grant access to your existing keys).
- In Google Cloud Console, add `http://localhost:8000/api/auth/callback`
  to the OAuth client's Authorized redirect URIs — otherwise local sign-in
  fails with `redirect_uri_mismatch`.

`backend/.env.local` and `backend/data-dev/` are gitignored, so secrets
and local artifacts stay off the remote.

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
| `OPENAI_MODEL` | `gpt-5.4-nano` | Model used for segment analysis |
| `WHISPER_MODEL_SIZE` | `large-v3-turbo` | Whisper model: `tiny`, `base`, `small`, `medium`, `large-v3`, `large-v3-turbo` |
| `WHISPER_DEVICE` | `cuda` | `cpu` or `cuda` (GPU) |
| `WHISPER_COMPUTE_TYPE` | `int8` | `int8`, `float16`, or `float32` |
| `DATA_DIR` | `./data` | Where uploads and generated clips are stored |
| `STORAGE_BACKEND` | `local` | `local` or `s3` (enables Cloudflare R2 / S3 uploads) |
| `S3_BUCKET` | — | R2/S3 bucket name (required when `STORAGE_BACKEND=s3`) |
| `S3_REGION` | `us-east-1` | Bucket region (`auto` for Cloudflare R2) |
| `S3_ACCESS_KEY` | — | R2/S3 access key ID |
| `S3_SECRET_KEY` | — | R2/S3 secret access key |
| `S3_ENDPOINT_URL` | — | Custom endpoint for R2: `https://<account_id>.r2.cloudflarestorage.com` |

Larger Whisper models are more accurate but slower. `base` is a good default; use `small` or `medium` for better results if you have the hardware.

### GPU Acceleration (Optional)

To enable NVIDIA GPU acceleration for faster transcription with larger Whisper models:

1. **Install CUDA Toolkit 12.6** (on WSL2/Linux):
   ```bash
   wget https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb
   sudo dpkg -i cuda-keyring_1.1-1_all.deb
   sudo apt update
   sudo apt install cuda-toolkit-12-6
   ```

2. **Configure PATH** — Add to `~/.bashrc`:
   ```bash
   export PATH="/usr/local/cuda/bin:$PATH"
   export LD_LIBRARY_PATH="/usr/local/cuda/lib64:${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
   ```
   Then run `source ~/.bashrc` or open a new terminal.

3. **Install cuDNN**:
   ```bash
   sudo apt install nvidia-cudnn
   ```

4. **Update backend/.env**:
   ```env
   WHISPER_DEVICE=cuda
   WHISPER_COMPUTE_TYPE=float16
   WHISPER_MODEL_SIZE=medium  # or large-v3 for best quality
   ```

For detailed instructions and troubleshooting, see [docs/gpu-setup.md](docs/gpu-setup.md).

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
