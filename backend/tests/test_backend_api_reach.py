"""Every API route this app answers must be a route somebody actually asks for.

`test_frontend_api_paths.py` checks the seam from one side - a URL the browser
builds has to be a URL the router matches. This is the same seam from the other
side, and it catches the opposite mistake: a route nobody asks for.

That one is quieter, because a route with no caller reports nothing at all. It
is not a 404 in a network log, it is silence - and it keeps its tests, its
imports and its handler body for ever. `GET /api/jobs/{job_id}/frame` lived that
way: no page, no component and no payload in this app ever named it, while the
handler it kept fetched the job's whole source video (up to two gigabytes) to
answer one request, shelled out to ffmpeg through a bare `subprocess.run` with
no timeout - the only ffmpeg call in the app outside the `run_ffmpeg` seam -
holding one of the four CPU-pool slots that belong to the pipeline's encoding,
and wrote a full-resolution near-lossless JPEG per distinct timestamp into a
`frames/` directory nothing has ever swept.

A route counts as asked for if either half of the app names it:

* the frontend builds the URL, which is what the sibling guard already extracts;
* or this app composes it into a payload it sends - a clip's `poster_url`, a
  scene's thumbnail URL, an export's `download_url`. The browser fetches those
  as `<img src>` or `<video src>`, so the frontend never spells them out.

What is left over has to be named here with a reason, so that a route reachable
only from outside the app stays distinguishable from one nobody reaches at all.
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

import pytest
from starlette.routing import Match

from app.main import app
from tests.test_frontend_api_paths import PROBE, frontend_api_paths

APP_SRC = Path(__file__).resolve().parents[1] / "app"

# A route the browser does reach, by a means that is not a `fetch` from this
# frontend's sources - so neither half of the app can name it as a string.
REACHED_OUTSIDE_THE_APP = {
    "/api/auth/login": "a whole-page navigation, not a fetch: the browser is sent to Google",
    "/api/health": "the deployment's liveness probe, which is not a browser at all",
}

# A route with no caller anywhere. Each of these is a capability the API offers
# and no page uses yet; none of them costs anything until somebody calls it,
# which is why they are recorded rather than removed. A new line here should be
# an argument, not a reflex - the default answer for a route nobody asks for is
# to delete it.
NO_BROWSER_CALLER = {
    "/api/jobs/{job_id}/clips": "the job's own page carries its clips; this is the suite's read-only probe",
    "/api/clips/{clip_id}/performance": "social metrics per export; there is no analytics page yet",
    "/api/prompt-presets/global": "the admin-only half of preset creation; no admin UI for it yet",
    "/api/audio/{audio_id}/file": "plays back an uploaded music bed; no project page previews one",
    "/api/overlays/{overlay_id}/file": "same, for an intro/outro card",
    "/api/watermarks/{watermark_id}/file": "same, for a logo",
}


def _concrete(path: str) -> str:
    """A route template with its parameters filled in, so it can be matched."""
    return re.sub(r"\{[^}]+\}", PROBE, path)


def _string_literals(tree: ast.AST) -> list[str]:
    """Every string this module builds, with f-string holes marked, and with
    docstrings left out - a route named only in prose is not a caller.

    An f-string's own literal pieces are skipped as well, because the piece
    before the first hole is a prefix of a path rather than a path: emitting
    `/api/clips/` out of `f"/api/clips/{job_id}/{filename}"` would let a route
    at that prefix read as reached by a URL that never names it."""
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                skip.add(id(body[0].value))
        elif isinstance(node, ast.JoinedStr):
            skip.update(id(v) for v in node.values if isinstance(v, ast.Constant))

    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in skip:
                found.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    parts.append(value.value)
                else:
                    parts.append(PROBE)
            found.append("".join(parts))
    return found


def backend_composed_paths() -> set[str]:
    """The `/api/...` URLs this app puts into the payloads it sends."""
    paths: set[str] = set()
    for file in sorted(APP_SRC.rglob("*.py")):
        for literal in _string_literals(ast.parse(file.read_text())):
            for match in re.finditer(r"/api/[A-Za-z0-9_\-./{}]*", literal):
                paths.add(_concrete(match.group(0)).rstrip("/"))
    return paths


def _asked_for() -> set[str]:
    asked = {path for _, path in frontend_api_paths()}
    return asked | backend_composed_paths()


def _matches(route, path: str) -> bool:
    scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
    return route.matches(scope)[0] in (Match.FULL, Match.PARTIAL)


def api_routes() -> list[str]:
    return sorted(
        {
            route.path
            for route in app.routes
            if getattr(route, "path", "").startswith("/api")
        }
    )


@functools.lru_cache(maxsize=1)
def unreached_routes() -> frozenset[str]:
    """Every API route path that nothing on either side of the app asks for."""
    asked = _asked_for()
    unreached = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api"):
            continue
        if not any(_matches(route, one) for one in asked):
            unreached.add(path)
    return frozenset(unreached)


def test_the_scan_finds_the_apps_own_urls() -> None:
    """A scan that finds nothing would pass the guard below vacuously."""
    composed = backend_composed_paths()
    assert f"/api/clips/{PROBE}/poster" in composed  # models.poster_url_for
    assert f"/api/jobs/{PROBE}/scenes/{PROBE}/thumbnail" in composed  # routes.jobs
    assert f"/api/clips/{PROBE}/{PROBE}" in composed  # a clip's own file
    # And the prose that names a route in a docstring is not counted as a caller,
    # nor is the leading literal piece of an f-string that builds a longer path.
    assert "/api/jobs/{id}/transcript" not in composed
    assert "/api/clips" not in composed


def test_there_are_api_routes_to_check() -> None:
    assert len(api_routes()) > 80


@pytest.mark.parametrize("path", api_routes(), ids=lambda v: str(v))
def test_every_api_route_is_asked_for_by_somebody(path: str) -> None:
    if path in REACHED_OUTSIDE_THE_APP or path in NO_BROWSER_CALLER:
        return
    assert path not in unreached_routes(), (
        f"{path} is a route no page builds and no payload names. Either wire it "
        "up, delete it, or add it to REACHED_OUTSIDE_THE_APP / NO_BROWSER_CALLER "
        "in this file with the reason."
    )


def test_the_allowlists_do_not_outlive_their_routes() -> None:
    """An allowlist entry for a route that is gone, or that now has a caller, is
    a line that would silently excuse the next one."""
    routes = set(api_routes())
    unreached = unreached_routes()
    for path, reason in {**REACHED_OUTSIDE_THE_APP, **NO_BROWSER_CALLER}.items():
        assert path in routes, f"{path} is allowed for but is not a route any more"
        assert path in unreached, f"{path} has a caller now; drop it from the allowlist"
        assert reason, f"{path} is allowed for with no reason given"


def test_a_route_nobody_asks_for_is_reported() -> None:
    """The guard is only worth its runtime if it can fail. Adding a route and
    naming it nowhere is exactly the mistake it exists to catch."""
    unreached_routes.cache_clear()
    before = unreached_routes()
    app.add_api_route("/api/nothing-asks-for-this", lambda: None, methods=["GET"])
    try:
        unreached_routes.cache_clear()
        assert unreached_routes() - before == {"/api/nothing-asks-for-this"}
        with pytest.raises(AssertionError):
            test_every_api_route_is_asked_for_by_somebody("/api/nothing-asks-for-this")
    finally:
        app.routes[:] = [
            r for r in app.routes if getattr(r, "path", None) != "/api/nothing-asks-for-this"
        ]
        unreached_routes.cache_clear()


def test_the_dead_frame_endpoint_is_gone() -> None:
    """The route this guard was written over: a whole source video fetched and
    an ffmpeg run per request, for a picture nothing ever asked for."""
    assert f"/api/jobs/{PROBE}/frame" not in api_routes()
    assert not any(
        _matches(route, f"/api/jobs/{PROBE}/frame")
        for route in app.routes
        if getattr(route, "path", "").startswith("/api")
    )
