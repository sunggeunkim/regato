"""Answering a second request for something nobody has changed.

Some of what this app serves is large, is asked for again and again, and hardly
ever differs between two asks. A job's transcript is the clearest case: an hour
of speech is about 700 KB of JSON, the job page's transcript viewer fetches it
on mount, and the clip editor fetches the whole of it again every time anybody
opens a clip - twenty-one asks over a twenty-clip review, of which twenty were
for a document that had not moved. A clip's own files are the other case, and
they were worse: the poster on every card and the video behind it went out under
``no-store``, which forbids the browser from keeping a copy at all.

HTTP already has the answer and it costs one header. Send a validator with the
thing; when the browser offers that validator back on the next ask, reply 304
and no body, and the browser uses the copy it already has. There is no client
change to make - ``fetch`` uses the HTTP cache by default - and no way to serve
something stale, because the validator changes whenever the file does.

``Cache-Control: private, no-cache`` is what asks for that, rather than either
of the two things this app said before. ``no-store`` forbids the copy, so every
ask is the whole body again. A plain ``max-age`` (what the object store's own
responses carry) lets the browser skip the ask entirely, which is cheaper still
but serves whatever it has for the length of the window - wrong for a file this
app rewrites in place, which a clip re-captioned in the editor is. ``no-cache``
means "keep it, but ask me every time": one round trip, no body, and an edit is
visible on the next ask.

The validator is the file's own modification time and size, which is exactly
what Starlette's ``FileResponse`` derives its ETag from - deliberately, because
the clip file route answers 200 from a ``FileResponse`` and 304 from here, and
two validators for one file would mean the client's copy never matches and the
revalidation buys nothing. It is also free: one ``stat``, where hashing the
document's contents would be 1.4 ms of the event loop per request for an hour of
speech, and would mean reading all 700 KB back even on the asks that answer 304.
The cost of naming a file rather than its bytes is that a file re-fetched from
the object store onto a machine that had lost it gets a new modification time
and so a new validator; that spends one full response and then settles.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from starlette.responses import FileResponse, Response

#: Keep a copy, and revalidate before every use. Private because everything
#: served through these routes belongs to one account.
CACHE_CONTROL = "private, no-cache"


def etag_for_stat(stat_result: os.stat_result) -> str:
    """The validator Starlette's ``FileResponse`` derives from the same stat.

    Byte-for-byte the same string, on purpose - see the module docstring.
    """
    base = f"{stat_result.st_mtime}-{stat_result.st_size}"
    return '"' + hashlib.md5(base.encode(), usedforsecurity=False).hexdigest() + '"'


def is_unchanged(if_none_match: str | None, etag: str) -> bool:
    """Whether the client already holds the version named by ``etag``.

    ``If-None-Match`` is a list of entity tags, or ``*`` meaning "any version at
    all". It is compared weakly, so ``W/"x"`` and ``"x"`` are the same version -
    the weak marker says the two copies are equivalent for the client's purpose,
    which is exactly the question being asked.
    """
    if not if_none_match:
        return False
    offered = [tag.strip() for tag in if_none_match.split(",")]
    if "*" in offered:
        return True
    return any(_weak(tag) == _weak(etag) for tag in offered if tag)


def _weak(tag: str) -> str:
    return tag[2:] if tag.startswith("W/") else tag


def not_modified(etag: str) -> Response:
    """The empty 304 answer, carrying the validator the client offered back."""
    return Response(
        status_code=304,
        headers={"ETag": etag, "Cache-Control": CACHE_CONTROL},
    )


def strong_form(if_none_match: str) -> str:
    """The same list of tags with every weak marker taken off.

    A weak validator says two copies are equivalent for the client's purpose,
    which is exactly the question a revalidation asks, so ``W/"x"`` and ``"x"``
    name the same version here - :func:`is_unchanged` already compares them that
    way. This is that rule for the one comparison this app does not make itself:
    the object store's, when the client's tag is handed to it. A store compares
    strictly, and nginx weakens a strong tag whenever it compresses a response,
    so passing what arrived through unchanged would mean the tag never matched
    and the revalidation bought nothing.
    """
    return ", ".join(_weak(tag.strip()) for tag in if_none_match.split(",") if tag.strip())


def file_response(
    path: Path,
    if_none_match: str | None,
    *,
    media_type: str | None = None,
    filename: str | None = None,
) -> Response | None:
    """Serve a file off this machine, revalidated - or ``None`` if it is gone.

    The one home for the local half of every route that serves a stored file:
    a clip's video and its poster, a job's source video, a scene thumbnail, a
    project's audio track, overlay and watermark. Each of those used to build a
    bare ``FileResponse``, which carries a validator but never answers 304 and
    (except on the clip route) said nothing at all about caching - so a browser
    was left to guess how long its copy was good for.

    ``None`` rather than a 404 because the routes disagree about what a missing
    file means and say so in their own words.
    """
    try:
        stat_result = os.stat(path)
    except OSError:
        return None

    etag = etag_for_stat(stat_result)
    if is_unchanged(if_none_match, etag):
        return not_modified(etag)

    response = FileResponse(
        path=path,
        media_type=media_type,
        filename=filename,
        stat_result=stat_result,
    )
    response.headers["Cache-Control"] = CACHE_CONTROL
    return response
