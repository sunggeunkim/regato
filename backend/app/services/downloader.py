from pathlib import Path

import yt_dlp

from app.event_bus import event_bus


def download_video(url: str, output_path: Path, job_id: str) -> tuple[Path, str | None]:
    """Download a YouTube video using yt-dlp. Returns (path, video_title)."""

    def progress_hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            downloaded = d.get("downloaded_bytes", 0)
            if total > 0:
                pct = int(downloaded / total * 100)
                event_bus.publish(
                    job_id,
                    "progress",
                    {
                        "step": "download",
                        "percent": pct,
                        "message": f"Downloading... {pct}%",
                    },
                )

    opts = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best",
        "outtmpl": str(output_path),
        "merge_output_format": "mp4",
        "progress_hooks": [progress_hook],
        "quiet": True,
        "no_warnings": True,
    }

    video_title = None
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if info:
            video_title = info.get("title")

    return output_path, video_title
