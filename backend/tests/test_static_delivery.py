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

import pytest
from sse_starlette.sse import EventSourceResponse
from starlette.responses import JSONResponse

NGINX_CONF = Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf"

#: What sse_starlette actually sends on the progress stream, read from the
#: library rather than typed here, so a rename upstream is a red test rather
#: than a guard that quietly stops covering anything.
SSE_MEDIA_TYPE = inspect.signature(EventSourceResponse.__init__).parameters["media_type"].default


def _directives(conf: str) -> list[tuple[str, list[str]]]:
    """Every ``name arg arg;`` directive in an nginx config, comments dropped.

    Blocks are flattened away: this file's directives are all at server or
    location level and nothing here turns on which block a directive sits in.
    """
    without_comments = re.sub(r"#[^\n]*", "", conf)
    found = []
    # A brace ends a statement just as a semicolon does, so `server {` is the
    # block header rather than the first word of the directive under it.
    for statement in re.split(r"[;{}]", without_comments):
        parts = statement.split()
        if parts:
            found.append((parts[0], parts[1:]))
    return found


@pytest.fixture(scope="module")
def directives() -> list[tuple[str, list[str]]]:
    return _directives(NGINX_CONF.read_text())


@pytest.fixture(scope="module")
def gzip_types(directives) -> set[str]:
    return {arg for name, args in directives if name == "gzip_types" for arg in args}


def _values(directives, name: str) -> list[str]:
    return [args[0] for found, args in directives if found == name and args]


def test_the_parser_reads_this_file(directives):
    """The scan is not vacuous: it finds the directives that were always here."""
    assert ("listen", ["80"]) in directives
    assert "proxy_pass" in {name for name, _ in directives}


def test_compression_is_switched_on(directives):
    """Without this the nginx image's own commented-out default stands."""
    assert _values(directives, "gzip") == ["on"]


def test_the_proxied_api_is_compressed_too(directives):
    """The JSON is behind the reverse proxy, and nginx leaves a proxied
    response alone unless told otherwise - which is where most of the bytes
    are."""
    assert _values(directives, "gzip_proxied") != []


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
