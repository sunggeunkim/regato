FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# A JavaScript runtime, for yt-dlp rather than for us.
#
# YouTube's player is JavaScript, and yt-dlp has to run part of it to work out
# the URLs of the good formats. Without a runtime it says so - "YouTube
# extraction without a JS runtime has been deprecated" - and falls back to a
# restricted client that YouTube is steadily closing off, which is how this
# image ended up seeing exactly one format for a video that has seven, and that
# one 360p. Deno is the runtime yt-dlp enables by default.
#
# Copied from the published binary image rather than installed, the same way
# uv is above: one pinned version, no install script, no extra layers.
COPY --from=denoland/deno:bin-2.9.5 /deno /usr/local/bin/deno

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY app/ ./app/

ENV DATA_DIR=/app/data

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=5 --start-period=30s \
    CMD curl -f http://localhost:8000/api/health || exit 1

CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
