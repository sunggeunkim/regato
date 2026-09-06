"""A YouTube fetch is refused once it would exceed 3 GB.

The cap lives in the downloader's progress hook, which yt-dlp calls with the
size it has been told and the bytes it has already written. A stand-in that
never fires those hooks would pass a downloader that had dropped the check.
"""

from pathlib import Path

import pytest

from app.services import downloader

WATCH_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
THREE_GB = 3 * 1024 * 1024 * 1024


class _ReportingYoutubeDL:
    """Stands in for yt-dlp and fires progress_hooks the way it does."""

    def __init__(self, opts, *, total_bytes=0, downloaded_bytes=0):
        self.opts = opts
        self.total_bytes = total_bytes
        self.downloaded_bytes = downloaded_bytes

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url: str, download: bool = False) -> dict:
        if download:
            report = {"status": "downloading", "downloaded_bytes": self.downloaded_bytes}
            if self.total_bytes:
                report["total_bytes"] = self.total_bytes
            for hook in self.opts.get("progress_hooks") or []:
                hook(report)
            out = Path(self.opts["outtmpl"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"ok")
        return {"id": "dQw4w9WgXcQ", "title": "Video"}


def _install(monkeypatch, *, total_bytes=0, downloaded_bytes=0):
    def factory(opts):
        return _ReportingYoutubeDL(
            opts, total_bytes=total_bytes, downloaded_bytes=downloaded_bytes
        )

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", factory)


def test_a_three_gigabyte_video_is_accepted(tmp_path, monkeypatch):
    _install(monkeypatch, total_bytes=THREE_GB)
    output = tmp_path / "source.mp4"

    path, title, size = downloader.download_video(WATCH_URL, output, "job-1")

    assert path == output
    assert output.read_bytes() == b"ok"
    assert title == "Video"
    assert size == 2


def test_a_video_over_three_gigabytes_is_refused(tmp_path, monkeypatch):
    _install(monkeypatch, total_bytes=THREE_GB + 1)
    output = tmp_path / "source.mp4"

    with pytest.raises(ValueError, match="exceeds 3 GB limit"):
        downloader.download_video(WATCH_URL, output, "job-1")

    assert not output.exists()


def test_a_download_with_no_total_still_stops_at_three_gigabytes(tmp_path, monkeypatch):
    _install(monkeypatch, downloaded_bytes=THREE_GB + 1)
    output = tmp_path / "source.mp4"

    with pytest.raises(ValueError, match="exceeds 3 GB limit"):
        downloader.download_video(WATCH_URL, output, "job-1")

    assert not output.exists()
