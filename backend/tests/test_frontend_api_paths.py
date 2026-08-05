"""Every API path the browser asks for must be a path this app answers.

The failure this guards against is silent on both sides. The frontend writes a
URL, the backend never grows a route for it, and nothing goes red: the request
404s, the component's error branch renders nothing, and the only trace is a line
in a network log nobody is reading. `GET /api/jobs/{id}/thumbnail-strip` lived
that way for the whole life of the clip editor - a filmstrip under the trim
timeline that has never shown a single frame, asking a route that does not
exist once per editor open and again on every mouse move of a trim drag
(measured in headless Chrome against the real component: 1 request on open and
27 across a three-second drag, all of them 404s).

So the rule is checked from the one side that can see both: walk the frontend's
sources for the URLs it builds, and ask this app's router whether anything
matches them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from starlette.routing import Match

from app.main import app

FRONTEND_SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"

# The template placeholder a path parameter is probed with. Any non-empty value
# with no slash in it works - the router only has to reach a match.
PROBE = "x"


def _frontend_files() -> list[Path]:
    return sorted(
        p
        for p in FRONTEND_SRC.rglob("*")
        if p.suffix in (".js", ".jsx") and ".test." not in p.name
    )


def _template_literals(source: str) -> list[str]:
    """Every backtick template in `source` that names an API path.

    Returned with each `${...}` expression collapsed to a single NUL, so the
    caller can tell a whole-segment substitution (a path parameter) from one
    glued onto the end of the string (a query suffix).
    """
    found: list[str] = []
    i = 0
    while i < len(source):
        if source[i] != "`":
            i += 1
            continue
        i += 1
        out: list[str] = []
        while i < len(source) and source[i] != "`":
            if source[i] == "\\":
                out.append(source[i : i + 2])
                i += 2
                continue
            if source.startswith("${", i):
                # Skip the expression, matching braces and nested templates.
                depth = 1
                i += 2
                while i < len(source) and depth:
                    if source[i] == "`":
                        # A nested template: skip it whole.
                        i += 1
                        while i < len(source) and source[i] != "`":
                            i += 2 if source[i] == "\\" else 1
                    elif source[i] == "{":
                        depth += 1
                    elif source[i] == "}":
                        depth -= 1
                    i += 1
                out.append("\0")
                continue
            out.append(source[i])
            i += 1
        i += 1
        found.append("".join(out))
    return found


def _api_path(template: str) -> str | None:
    """The router path a frontend template asks for, or None if it names none.

    A template starts at the API root either as `${API_BASE}/...` - which the
    literal scan sees as a leading NUL - or as a plain `/api/...`.
    """
    if template.startswith("\0/"):
        path = "/api" + template[1:]
    elif template.startswith("/api/"):
        path = template
    else:
        return None

    # A `?` in the literal starts the query string, and so does a substitution
    # glued to the tail of a segment rather than standing as one (`/admin/users${params}`,
    # `/projects${qs ? "?..." : ""}`) - those build a query, not a path.
    path = path.split("?", 1)[0]
    segments = path.split("/")
    kept: list[str] = []
    for segment in segments:
        if "\0" in segment and segment != "\0":
            # `users${params}` is the path `users` with a query built onto it.
            kept.append(segment.split("\0", 1)[0])
            break
        kept.append(segment.replace("\0", PROBE))
    path = "/".join(kept).rstrip("/")
    return path if path != "/api" else None


def _answered(path: str) -> bool:
    """Whether any route on the app matches `path`, whatever the method.

    PARTIAL is a path match with a method this route does not take, which is
    still a path the app answers - the method comes from the `fetch` options
    rather than from the URL, so it is not what this guard is about.
    """
    scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
    return any(
        route.matches(scope)[0] in (Match.FULL, Match.PARTIAL) for route in app.routes
    )


def frontend_api_paths() -> list[tuple[str, str]]:
    """(source file, router path) for every API URL the frontend builds."""
    paths: list[tuple[str, str]] = []
    for file in _frontend_files():
        for template in _template_literals(file.read_text()):
            path = _api_path(template)
            if path:
                paths.append((str(file.relative_to(FRONTEND_SRC.parent.parent)), path))
    return paths


def test_the_scan_finds_the_frontends_api_calls() -> None:
    """A scan that finds nothing would pass the guard below vacuously."""
    paths = {path for _, path in frontend_api_paths()}
    assert len(paths) > 50, f"only found {len(paths)} API paths in the frontend"
    # A few shapes the extraction has to get right to be worth anything.
    assert "/api/jobs" in paths  # a bare collection
    assert f"/api/jobs/{PROBE}/transcript" in paths  # a path parameter mid-path
    assert f"/api/clips/{PROBE}/version/{PROBE}" in paths  # two of them
    assert "/api/clip-library" in paths  # a query string dropped
    assert "/api/admin/users" in paths  # a query glued on as a substitution
    assert "/api/projects" in paths  # a conditional query suffix


@pytest.mark.parametrize("file,path", frontend_api_paths(), ids=lambda v: str(v))
def test_the_backend_answers_every_api_path_the_frontend_asks_for(
    file: str, path: str
) -> None:
    assert _answered(path), (
        f"{file} builds {path!r}, which no route on this app matches. "
        "The browser gets a 404 and the component quietly renders nothing."
    )


def test_a_path_no_route_matches_is_reported() -> None:
    """The guard is only worth its runtime if it can fail."""
    assert not _answered("/api/jobs/x/thumbnail-strip")
    assert _answered("/api/jobs/x/scenes/0/thumbnail")
