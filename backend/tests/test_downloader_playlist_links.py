"""A link carrying a playlist is a link to the one video it names.

YouTube hands out watch links with a "list=" on them by itself - "list=WL" from
Watch Later, "list=RD..." from a radio, a plain "list=PL..." from any playlist
page - and the source key deliberately normalises that away, because it says how
the link was copied and not which video it is.

The downloader has to agree. If it fetches the playlist instead, the job is
about a video nobody asked for, and the transcript filed against the key names a
video those bytes are not of - which every later job about the real video then
reuses. See ADR 0005 and ADR 0006.
"""

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from app.services import downloader

WATCH_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLsomeplaylist"
PLAYLIST_FIRST_VIDEO = "fOT0BUpITw8"


class FakeYoutubeDL:
    """Stands in for yt-dlp, and resolves a playlist link the way it does.

    Given a watch URL carrying "list=", yt-dlp hands it to the playlist
    extractor unless it has been told not to, and downloads the playlist's first
    video rather than the one in "v=". A stand-in that quietly returned the
    video anyway would pass code the real tool downloads the wrong video for -
    which is exactly the mistake this file exists to catch.
    """

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url: str, download: bool = False) -> dict:
        query = parse_qs(urlparse(url).query)
        if "list" in query and not self.opts.get("noplaylist"):
            video_id = PLAYLIST_FIRST_VIDEO
        else:
            video_id = query.get("v", [""])[0]

        if download:
            out = Path(self.opts["outtmpl"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(video_id)
        return {"id": video_id, "title": f"Video {video_id}", "duration": 12.0}


@pytest.fixture(autouse=True)
def _fake_ytdlp(monkeypatch):
    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", FakeYoutubeDL)


def test_a_link_carrying_a_playlist_downloads_the_video_it_names(tmp_path):
    output = tmp_path / "source.mp4"

    _, title, _ = downloader.download_video(WATCH_URL, output, "job-1")

    assert output.read_text() == "dQw4w9WgXcQ", (
        "downloaded the playlist's first video instead of the one the link names"
    )
    assert title == "Video dQw4w9WgXcQ"


def test_a_preview_describes_the_video_the_job_would_be_about(tmp_path):
    metadata = downloader.get_video_metadata(WATCH_URL)

    assert metadata["title"] == "Video dQw4w9WgXcQ"


def test_an_ordinary_link_is_unaffected(tmp_path):
    output = tmp_path / "source.mp4"

    downloader.download_video(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ", output, "job-1"
    )

    assert output.read_text() == "dQw4w9WgXcQ"
