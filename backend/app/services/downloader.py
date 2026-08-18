import ipaddress
import socket
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

from app.config import settings
from app.event_bus import event_bus


def validate_url(url: str) -> None:
    """Reject non-HTTP(S) schemes and private/loopback IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Only HTTP(S) URLs are allowed, got: {parsed.scheme}")
    if not parsed.hostname:
        raise ValueError("Invalid URL: missing hostname")
    try:
        ip = ipaddress.ip_address(socket.gethostbyname(parsed.hostname))
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise ValueError("URLs pointing to internal/private addresses are not allowed")
    except socket.gaierror:
        pass  # Hostname didn't resolve — let yt-dlp handle it


def _format_bytes(bytes_val: int) -> str:
    """Format bytes as human-readable size string."""
    if bytes_val >= 1_073_741_824:  # 1 GB
        return f"{bytes_val / 1_073_741_824:.1f} GB"
    elif bytes_val >= 1_048_576:  # 1 MB
        return f"{bytes_val / 1_048_576:.1f} MB"
    else:
        return f"{bytes_val / 1024:.1f} KB"


def download_video(url: str, output_path: Path, job_id: str) -> tuple[Path, str | None, int]:
    """Download a YouTube video using yt-dlp. Returns (path, video_title, file_size_bytes)."""
    validate_url(url)

    def progress_hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            downloaded = d.get("downloaded_bytes", 0)

            # Enforce 1 GB size limit
            MAX_BYTES = 1_073_741_824  # 1 GB
            if total > MAX_BYTES:
                raise ValueError(f"Video file size ({_format_bytes(total)}) exceeds 1 GB limit")
            if downloaded > MAX_BYTES:
                raise ValueError(f"Downloaded size ({_format_bytes(downloaded)}) exceeds 1 GB limit")

            if total > 0:
                pct = int(downloaded / total * 100)
                msg = f"Downloading... {pct}% ({_format_bytes(downloaded)} / {_format_bytes(total)})"
            else:
                msg = f"Downloading... ({_format_bytes(downloaded)})"
                pct = 0

            event_bus.publish(
                job_id,
                "progress",
                {
                    "step": "download",
                    "percent": pct,
                    "message": msg,
                },
            )

    opts = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
        "outtmpl": str(output_path),
        "merge_output_format": "mp4",
        "progress_hooks": [progress_hook],
        "quiet": True,
        "no_warnings": True,
        # Fetch the one video the link names, never the playlist it was copied
        # out of. YouTube hands out watch links carrying "list=WL" or a "list=RD"
        # radio all by itself, and left to its own devices yt-dlp treats those as
        # a request for the playlist and downloads its *first* video instead.
        #
        # That is a job about a video nobody asked for, and it is worse than it
        # looks: the source key is read from the "v=" parameter, so the job -
        # and the transcript filed against that key, which every other job about
        # the real video will then reuse - would be named after a video these
        # bytes are not of. See ADR 0005 and ADR 0006.
        "noplaylist": True,
        # Let yt-dlp fetch the JavaScript that unlocks YouTube's media URLs.
        #
        # YouTube signs those URLs, and the signature is computed by JavaScript
        # in its player. yt-dlp runs that with deno (installed in the image),
        # but the *solver* it runs is shipped separately and is not fetched
        # unless this says so. Without it the signature is not solved, the URLs
        # are handed to the downloader unsigned, and every one of them comes
        # back "HTTP Error 403: Forbidden" - after extraction has apparently
        # succeeded, which is what makes it so confusing to read.
        #
        # Both halves are needed and neither is enough alone: verified against
        # production, where deno alone still 403s and this alone downloads.
        "remote_components": ["ejs:github"],
    }

    if settings.ytdlp_cookies_from_browser:
        opts["cookiesfrombrowser"] = (settings.ytdlp_cookies_from_browser,)
    elif settings.ytdlp_cookies_file:
        opts["cookiefile"] = settings.ytdlp_cookies_file

    video_title = None
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info:
            video_title = info.get("title")

    file_size_bytes = output_path.stat().st_size if output_path.exists() else 0
    return output_path, video_title, file_size_bytes


def get_video_metadata(url: str) -> dict:
    """Extract video metadata without downloading using yt-dlp."""
    validate_url(url)
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        # The preview has to describe the video the job would be about, which
        # for a link carrying a playlist is the one in "v=" and not the
        # playlist's first entry. See download_video.
        "noplaylist": True,
    }

    if settings.ytdlp_cookies_from_browser:
        opts["cookiesfrombrowser"] = (settings.ytdlp_cookies_from_browser,)
    elif settings.ytdlp_cookies_file:
        opts["cookiefile"] = settings.ytdlp_cookies_file

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise ValueError("Could not extract video metadata")

    return {
        "title": info.get("title"),
        "duration": info.get("duration"),
        "resolution": f"{info.get('width', '?')}x{info.get('height', '?')}",
        "thumbnail": info.get("thumbnail"),
        "uploader": info.get("uploader"),
        "view_count": info.get("view_count"),
    }
