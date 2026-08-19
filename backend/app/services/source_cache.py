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
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# YouTube paths whose next segment is the video id.
_ID_CARRYING_PATHS = ("shorts", "embed", "live", "v")

# A YouTube video id is exactly eleven characters of URL-safe base64. Anything
# else in the id position is not an id, whatever the link looked like, so it
# takes the "unknown video" path rather than being stored verbatim. Without
# this a link can carry an arbitrarily long string into a bounded column and
# turn job creation into a database error.
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")

# A sha256 digest as hexdigest() writes it: 64 lower-case hex characters.
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")

# What may follow each kind, checked against the shape that kind's minter
# produces rather than against "anything without a slash in it". Both patterns
# already exclude the dot and the slash, so a key still cannot climb out of the
# directory it names - but they also refuse a value that is path-safe and yet
# no minter could have made, such as ``youtube:short``. A key of the wrong
# shape is a corrupted or hand-written one, and giving it a directory files a
# video under a name nothing will look up again.
# Its keys are also the two directories a key can name.
_KEY_VALUE = {"youtube": _VIDEO_ID, "sha256": _SHA256_HEX}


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

    if not video_id or not _VIDEO_ID.fullmatch(video_id):
        return None
    return f"youtube:{video_id}"


def source_key_path(source_key: str | None) -> str:
    """The key as a path: ``youtube:abc`` becomes ``youtube/abc``.

    Anything stored per video - the shared copy of the source video, a cached
    transcript - has to turn a key into somewhere to put it, both as a local
    file path and as an object key. That translation is decided once, here,
    rather than invented separately by each thing that needs it, because two
    independently invented layouts for the same identity is how a store ends up
    with the same video filed under two names.

    The colon does not survive the trip. It is percent-encoded in URLs and is
    an illegal filename character on Windows and on SMB shares, so it cannot be
    part of a path that has to work everywhere. Splitting on it instead gives
    one directory per kind of key, which also keeps a video id and a digest
    from ever sharing a name.

    ``None`` - the stored value for "unknown video" - is not a path and never
    becomes one. It is refused the same way any other non-key is, because a
    caller that forgot to check should hear it from here rather than from a
    crash somewhere further along.

    What comes out is unique per key only on a store that tells upper and lower
    case apart, which the places these paths are used - a Linux data directory
    and an S3-compatible bucket - do. YouTube ids are case sensitive, so two
    different videos can differ only in case; on a case-insensitive filesystem,
    Windows or SMB or default macOS, those two would land on one path. Anything
    that mirrors this layout onto such a store has to encode the id first.
    """
    if source_key is None:
        raise ValueError("not a source key: None")
    kind, _, value = source_key.partition(":")
    shape = _KEY_VALUE.get(kind)
    if shape is None or not shape.fullmatch(value):
        # Only keys this module minted may become paths. Anything else is a
        # caller mistake, and letting it through is how a "key" containing ..
        # or a slash turns into a write outside the directory it belongs in.
        raise ValueError(f"not a source key: {source_key!r}")
    return f"{kind}/{value}"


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


#: How much of a file to read at a time when hashing it. One piece is the
#: whole memory cost, however large the file.
_READ_SIZE = 1024 * 1024


def digest_file(path: Path) -> str:
    """The key for a file already on disk, read once in bounded pieces.

    Blocking, and the file is allowed to be gigabytes, so callers reach it
    through ``asyncio.to_thread`` rather than awaiting it on the loop.

    This is for an upload that arrived in chunks across several requests. A
    ``SourceDigest`` cannot span those: it holds a live hashlib object, which
    neither pickles nor copies, so there is no way to carry a half-finished
    digest from one request to the next. The assembled file is hashed once
    instead, at the moment it becomes a job - not on every run and not on every
    retry, which is what ADR 0005 rules out. A retry still inherits the key
    rather than recomputing it.

    Built on ``SourceDigest`` rather than on hashlib directly, so the
    ``sha256:{hex}`` format has exactly one definition and the two ways of
    arriving at a key cannot drift apart.
    """
    digest = SourceDigest()
    with open(path, "rb") as f:
        while True:
            piece = f.read(_READ_SIZE)
            if not piece:
                break
            digest.update(piece)
    return digest.key()
