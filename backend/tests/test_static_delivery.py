"""What the web server in front of this app is allowed to send uncompressed.

Everything the browser gets from this product is text until it reaches a video:
the app bundle, the stylesheet, and every JSON answer the API gives. Text
compresses about four to one, and the ``nginx`` image the frontend is built on
ships its own ``nginx.conf`` with ``gzip`` commented out - so a server that says
nothing about compression sends every byte at full size, and nothing anywhere
reports that as a problem.

Measured against ``nginx:alpine`` serving the real ``dist`` and proxying a
700 KB transcript: the app shell is 452,988 bytes on a first load against
125,720, and the transcript 700,966 bytes against 115,438.

Two things must stay *out* of it. Video and images are already compressed, so
compressing them again spends CPU for nothing. ``text/event-stream`` is the
progress channel: gzip holds bytes back until it has a block worth sending,
which is precisely what a stream of one small event at a time must not do.

The config lives in the frontend and the media types it has to cover are
decided by the backend's own responses, so this is checked from the one side
that can see both - the same argument ``test_frontend_api_paths.py`` makes about
URLs.
"""

import inspect
import re
from pathlib import Path
from typing import NamedTuple

import pytest
from sse_starlette.sse import EventSourceResponse
from starlette.responses import JSONResponse

NGINX_CONF = Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf"

#: The block every gzip directive here has to sit in. A `location` does not
#: inherit from a sibling `location`, so server scope is what makes one
#: `gzip_types` cover both the static bundle and the proxied API.
SERVER = ("server",)

#: What sse_starlette actually sends on the progress stream, read from the
#: library rather than typed here, so a rename upstream is a red test rather
#: than a guard that quietly stops covering anything.
SSE_MEDIA_TYPE = inspect.signature(EventSourceResponse.__init__).parameters["media_type"].default


class Directive(NamedTuple):
    """One ``name arg arg;`` statement, and the blocks it sits inside."""

    scope: tuple[str, ...]
    name: str
    args: list[str]


def _directives(conf: str) -> list[Directive]:
    """Every directive in an nginx config, with its block path, comments dropped.

    The scope is kept rather than flattened because in nginx it is half the
    meaning. A `location` block does not inherit a directive from a sibling
    `location`, so a `gzip_types` that drifted into `location /assets/` would
    leave the reverse proxy below it - which is where all the JSON is - sending
    every answer uncompressed. Flattened, that reads exactly like the config
    that works.
    """
    without_comments = re.sub(r"#[^\n]*", "", conf)
    found: list[Directive] = []
    scope: list[str] = []

    # A brace ends a statement just as a semicolon does, so `server {` is a
    # block header rather than the first word of the directive under it.
    for statement, terminator in re.findall(r"([^;{}]*)([;{}])", without_comments):
        parts = statement.split()
        if terminator == "{":
            scope.append(" ".join(parts))
        elif terminator == "}":
            assert scope, "a closing brace with no block open in nginx.conf"
            scope.pop()
        elif parts:
            found.append(Directive(tuple(scope), parts[0], parts[1:]))
    assert not scope, f"unclosed block in nginx.conf: {scope}"
    return found


@pytest.fixture(scope="module")
def directives() -> list[Directive]:
    return _directives(NGINX_CONF.read_text())


@pytest.fixture(scope="module")
def gzip_types(directives) -> set[str]:
    """What the *server* compresses, so a `gzip_types` shut inside one
    `location` cannot stand in for the whole server's answer."""
    return {
        arg
        for d in directives
        if d.name == "gzip_types" and d.scope == SERVER
        for arg in d.args
    }


def _values(directives, name: str, scope: tuple[str, ...] = SERVER) -> list[str]:
    return [d.args[0] for d in directives if d.name == name and d.args and d.scope == scope]


def test_the_parser_reads_this_file(directives):
    """The scan is not vacuous: it finds the directives that were always here."""
    assert Directive(SERVER, "listen", ["80"]) in directives
    assert "proxy_pass" in {d.name for d in directives}


def test_no_location_overrides_a_gzip_directive(directives):
    """Selecting the server's directives is only half the guard.

    Reading `gzip_types` at server scope proves the server compresses. It does
    not prove the reverse proxy does, because a `location /api/` that set its
    own `gzip_types` - or `gzip off` - would override the server's for every
    request that matched it, and the assertions below would go on passing on
    the strength of a value nothing uses.

    So no gzip directive may sit anywhere but at server scope, and a new one is
    covered without this test being touched.
    """
    misplaced = [
        (d.scope, d.name, d.args)
        for d in directives
        if d.name.startswith("gzip") and d.scope != SERVER
    ]

    assert misplaced == []


def test_the_parser_records_which_block_a_directive_sits_in(directives):
    """The scope is read, not assumed. `proxy_pass` is inside the API location
    and `gzip` is not, and the parser has to be able to tell them apart before
    any assertion below it means anything."""
    scopes = {d.name: {x.scope for x in directives if x.name == d.name} for d in directives}

    assert scopes["gzip"] == {SERVER}
    assert API in scopes["proxy_pass"]
    assert SERVER not in scopes["proxy_pass"]


def test_a_directive_shut_inside_one_location_is_not_the_servers():
    """The failure this guards against, spelled out.

    nginx does not hand a directive from one `location` to its siblings. A
    `gzip_types` that drifted into the static block would leave every proxied
    JSON answer uncompressed, and a parser that flattened the blocks away would
    read that config as identical to the working one.
    """
    drifted = _directives(
        """
        server {
            gzip on;
            location /assets/ { gzip_types application/json; }
            location /api/ { proxy_pass http://backend:8000; }
        }
        """
    )

    assert Directive(SERVER, "gzip", ["on"]) in drifted
    # Present in the file, absent from the server's answer, which is the point.
    assert "gzip_types" in {d.name for d in drifted}
    assert _values(drifted, "gzip_types") == []
    # And the sibling test above would catch it rather than shrugging.
    assert [d for d in drifted if d.name.startswith("gzip") and d.scope != SERVER] != []


def test_the_parser_follows_a_block_inside_a_block():
    """Scope is a path rather than a flag, so nesting has to survive it."""
    nested = _directives("http { server { location /a/ { gzip on; } gzip off; } }")

    assert [(d.scope, d.name, d.args) for d in nested] == [
        (("http", "server", "location /a/"), "gzip", ["on"]),
        (("http", "server"), "gzip", ["off"]),
    ]


def test_compression_is_switched_on(directives):
    """Without this the nginx image's own commented-out default stands."""
    assert _values(directives, "gzip") == ["on"]


def test_the_proxied_api_is_compressed_too(directives):
    """The JSON is behind the reverse proxy, and nginx leaves a proxied
    response alone unless told otherwise - which is where most of the bytes
    are."""
    permitted = _values(directives, "gzip_proxied")
    # Pinned to the value rather than to its presence: `gzip_proxied off` is
    # valid nginx and is nginx's own default, so a test that only asked whether
    # the directive was there would keep passing while every proxied answer
    # went out uncompressed - exactly the regression it is named for. The
    # conditional values (`expired`, `no-cache`, `auth`, ...) are no good here
    # either: they turn compression on only for responses carrying particular
    # upstream headers, and a job transcript carries none of them.
    assert permitted == ["any"]


def test_a_cache_in_front_is_told_the_encoding_varies(directives):
    assert _values(directives, "gzip_vary") == ["on"]


def test_the_app_bundle_and_stylesheet_are_compressed(gzip_types):
    """452,988 bytes of app shell against 125,720."""
    assert "text/css" in gzip_types
    assert {"application/javascript", "text/javascript"} <= gzip_types


def test_the_api_json_is_compressed(gzip_types):
    """Every answer FastAPI gives, including the 700 KB transcript."""
    assert JSONResponse.media_type == "application/json"
    assert JSONResponse.media_type in gzip_types


def test_the_progress_stream_is_not_compressed(gzip_types):
    """gzip buffers, and an SSE event that arrives in a batch is not progress."""
    assert SSE_MEDIA_TYPE == "text/event-stream"
    assert SSE_MEDIA_TYPE not in gzip_types


def test_already_compressed_media_is_not_compressed_again(gzip_types):
    """A clip, a poster and a scene thumbnail are the bulk of what this server
    moves, and gzip cannot make any of them smaller."""
    for media_type in ("video/mp4", "image/jpeg", "image/png", "application/zip"):
        assert media_type not in gzip_types
    assert not any(t.startswith(("video/", "audio/")) for t in gzip_types)


def test_tiny_answers_are_left_alone(directives):
    """A few hundred bytes cost more to compress than the header saves."""
    minimum = _values(directives, "gzip_min_length")
    assert minimum and int(minimum[0]) >= 256


API = ("server", "location /api/")

#: Where a video is uploaded, and the only place the ceiling comes off. Nested
#: inside the API location so it inherits the proxying above rather than
#: restating it - a sibling `location` would inherit none of it.
JOB_UPLOADS = ("server", "location /api/", "location /api/jobs")


def test_a_video_upload_is_not_capped_by_the_proxy(directives):
    """nginx's default request body ceiling is 1 MB, so a config that says
    nothing rejects every real video upload with a 413 before the backend's
    own limit is ever consulted. `0` disables the proxy's ceiling on purpose:
    the backend enforces `UPLOAD_MAX_SIZE_MB` while the bytes stream past and
    cleans up the partial file, and a second copy of that number here would
    drift silently the day someone changes the env var."""
    assert _values(directives, "client_max_body_size", JOB_UPLOADS) == ["0"]


def test_an_upload_streams_through_the_proxy_rather_than_spooling(directives):
    """By default nginx writes the whole request body to its own disk before
    forwarding a byte, so a 2 GB upload is written twice, the backend's
    streamed size check cannot refuse an oversized file until the transfer is
    already over, and the browser's progress bar measures bytes vanishing
    into a spool rather than bytes arriving."""
    assert _values(directives, "proxy_request_buffering", JOB_UPLOADS) == ["off"]


def test_the_video_upload_location_proxies_in_its_own_right(directives):
    """The nested block has to name its own upstream.

    nginx inherits headers and timeouts into a nested location but *not* the
    content handler, so a nested block without its own `proxy_pass` is not a
    reverse proxy at all: it falls through to the static root and answers every
    request under it with nginx's own 404. Nothing in the config looks wrong,
    and the surrounding assertions here all still pass - this was caught by
    posting to the location through real nginx, and is pinned so it cannot come
    back.
    """
    assert _values(directives, "proxy_pass", JOB_UPLOADS) == ["http://backend:8000"]


#: Where a chunk of a video is sent. Its own block because a chunk is larger
#: than any other body the API takes and smaller than a whole video.
API_UPLOADS = ("server", "location /api/", "location /api/uploads")


def test_the_chunk_upload_location_proxies_in_its_own_right(directives):
    """The same trap as the block above, and it has already been sprung once.

    nginx inherits headers and timeouts into a nested location but never the
    content handler, so a nested block without its own `proxy_pass` is not a
    reverse proxy at all - it falls through to the static root and answers 404.
    Nothing about the config looks wrong when that happens.
    """
    assert _values(directives, "proxy_pass", API_UPLOADS) == ["http://backend:8000"]


def test_a_chunk_is_large_enough_to_fit_but_still_bounded(directives):
    """The cross-layer number, and the reason this test is on the backend side.

    A chunk has to fit through the proxy or uploading breaks again, and the
    size it has to fit is a backend constant - so it is read from there rather
    than typed here, the same way this file takes its media types from
    `JSONResponse` rather than from a string.

    Bounded, unlike `/api/jobs`, because under the chunked design no single
    request ever carries a whole video.
    """
    from app.services.upload_session import CHUNK_SIZE

    ceiling = _values(directives, "client_max_body_size", API_UPLOADS)
    assert ceiling, "the chunk location must state its own ceiling"
    assert ceiling[0] != "0", "a chunk is bounded; only a whole video was not"
    assert _as_bytes(ceiling[0]) >= CHUNK_SIZE


def test_a_chunk_streams_through_rather_than_spooling(directives):
    """Same argument as for a whole video, just smaller: bytes forwarded as
    they arrive rather than written to this container's disk first."""
    assert _values(directives, "proxy_request_buffering", API_UPLOADS) == ["off"]


def _as_bytes(size: str) -> int:
    """nginx's size shorthand: a bare number is bytes, `k` and `m` scale it."""
    units = {"k": 1024, "m": 1024 * 1024, "g": 1024 * 1024 * 1024}
    if size[-1].lower() in units:
        return int(size[:-1]) * units[size[-1].lower()]
    return int(size)


def test_the_rest_of_the_api_keeps_a_ceiling(directives):
    """Lifting the ceiling is for the one route that can survive it.

    A job's source video is written to disk a chunk at a time against a running
    total, so an oversized one is refused mid-transfer. Every other upload this
    API takes - an overlay, a watermark, an audio track - is read into memory
    whole (`content = await file.read()`) with no limit of its own, so the
    proxy's ceiling is the only thing bounding them. Removing it for the whole
    of `/api/` would let any approved user hand the backend process - the same
    one running the pipeline - a body as large as they like.
    """
    ceiling = _values(directives, "client_max_body_size", API)

    assert ceiling, "the API location must keep a ceiling of its own"
    assert ceiling[0] != "0"
    # Generous enough for a short intro clip or a music track, small enough
    # that one buffered in memory is survivable.
    assert ceiling[0].endswith("m")
    assert int(ceiling[0].removesuffix("m")) <= 128
