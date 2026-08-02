"""Which video is a job about.

A *source key* names the video behind a job, so that two jobs about the same
video can be recognised as such. It has two forms:

- ``youtube:{video_id}`` for a YouTube link, so every way of writing a link to
  one video collapses to one key.
- ``sha256:{hex}`` for an uploaded file, so byte-identical uploads collapse to
  one key.

A source we cannot identify has no key at all. That is not a failure: it means
"unknown video", and a job with no key simply takes part in nothing that is
keyed on the video.
"""

import hashlib
import re
from urllib.parse import parse_qs, urlparse

# YouTube paths whose next segment is the video id.
_ID_CARRYING_PATHS = ("shorts", "embed", "live", "v")

# A YouTube video id is exactly eleven characters of URL-safe base64. Anything
# else in the id position is not an id, whatever the link looked like, so it
# takes the "unknown video" path rather than being stored verbatim. Without
# this a link can carry an arbitrarily long string into a bounded column and
# turn job creation into a database error.
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _is_youtube_host(host: str) -> bool:
    """True for youtube.com and its subdomains (www, m, music), and nothing else."""
    return host == "youtube.com" or host.endswith(".youtube.com")


def source_key_for_url(url: str | None) -> str | None:
    """The key for a submitted video URL, or None if we cannot identify it."""
    if not url:
        return None
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    segments = [part for part in parsed.path.split("/") if part]

    if host in ("youtu.be", "www.youtu.be"):
        # A short link is nothing but the id: youtu.be/<id>.
        video_id = segments[0] if segments else None
    elif not _is_youtube_host(host):
        # Some other site. We have no id scheme for it, and borrowing
        # YouTube's would let two unrelated videos land on one key.
        return None
    elif segments and segments[0] in _ID_CARRYING_PATHS:
        # /shorts/<id>, /embed/<id>, /live/<id>, /v/<id>.
        video_id = segments[1] if len(segments) > 1 else None
    else:
        # Everything else identifies the video with ?v=, and every other
        # parameter - the timestamp, the playlist, the share tracking - is
        # noise about how the link was copied, not about which video it is.
        video_id = parse_qs(parsed.query).get("v", [None])[0]

    if not video_id or not _VIDEO_ID.match(video_id):
        return None
    return f"youtube:{video_id}"


class SourceDigest:
    """The key for an uploaded file, built from the bytes as they arrive.

    An upload is streamed to disk in chunks, so the whole file is never in
    memory at once, and re-reading it afterwards to hash it would mean a second
    pass over gigabytes. Feed each chunk here as it is written instead: the
    hashing rides along on bytes already in hand.
    """

    def __init__(self) -> None:
        self._hash = hashlib.sha256()

    def update(self, chunk: bytes) -> None:
        self._hash.update(chunk)

    def key(self) -> str:
        return f"sha256:{self._hash.hexdigest()}"
