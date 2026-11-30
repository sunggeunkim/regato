"""What a job needs in order to fetch a YouTube video at full quality.

This guards a failure with no error in it. YouTube's player is JavaScript, and
yt-dlp has to run part of it to work out the URLs of the good formats. Without
a JavaScript runtime, and on a yt-dlp old enough to have lost the fallbacks, it
does not raise: it simply sees fewer formats and takes the worst one.

Measured on production, on one video with seven formats:

- yt-dlp 2026.02.04 with no runtime saw **one** format, 640x360.
- yt-dlp 2026.07.04 with deno saw all seven, and the app's own format string
  picked 1280x720.

Every YouTube job for at least a week came out 640x360, and every clip cut from
one was made from that. Nothing reported it, because the job succeeded. The
same gap is what turned an intermittent refusal into a failed job: with a
single format there is nothing to fall back to, so a 403 on it ends the run.

The floor moves when YouTube does. In November 2026 YouTube shipped player
`b485e332`, and the solver yt-dlp 2026.07.04 fetches for it crashed
(`a.addOnDisposeCallback is not a function`) under deno and node alike. With
the n challenge unsolved, the stream manifest listed zero fragments, and the
job failed with "The downloaded file is empty". yt-dlp 2026.11.23 solved the
same video's challenge and downloaded all 666 fragments with the app's own
options.

Both halves are checked here because either alone is not enough, and because
neither shows up in any other test - the download stage is stubbed everywhere,
which is right, and is exactly why the environment it would have run in needs
saying out loud somewhere.
"""

import re
from pathlib import Path

import yt_dlp

BACKEND = Path(__file__).resolve().parents[1]
DOCKERFILE = BACKEND / "Dockerfile"
DOWNLOADER = BACKEND / "app" / "services" / "downloader.py"

#: Where YouTube extraction was last known good, as (year, month, day).
#:
#: A floor rather than a pin: newer is always fine, and this only fails if
#: somebody resolves backwards. It is not the version this first worked on -
#: it is the version this was last *checked* on, because an older one does not
#: announce itself, it just quietly downloads 360p.
KNOWN_GOOD = (2026, 11, 23)

#: The runtimes yt-dlp will use. Deno is the one it enables by default.
JS_RUNTIMES = ("deno", "node", "bun")


def _version_of(raw: str) -> tuple[int, ...]:
    """`2026.07.04` and `2026.7.4` are the same version written two ways."""
    return tuple(int(part) for part in raw.split(".") if part.isdigit())


def test_the_installed_ytdlp_is_one_youtube_still_talks_to():
    """Read from the package rather than from the lockfile, because what
    matters is what a job will actually run, not what was resolved."""
    installed = _version_of(yt_dlp.version.__version__)

    assert installed >= KNOWN_GOOD, (
        f"yt-dlp {yt_dlp.version.__version__} predates the last version YouTube "
        f"extraction was checked against. It will not fail - it will download "
        f"360p and say nothing."
    )


def test_the_image_carries_a_javascript_runtime_for_ytdlp():
    """The half that is invisible in Python.

    Nothing imports a JS runtime, so nothing else in this suite would notice it
    missing - and neither does yt-dlp, beyond a warning nobody reads in a
    container log.
    """
    dockerfile = DOCKERFILE.read_text()
    # A runtime is only any use if it is on PATH, which for this image means
    # somewhere under /usr/local/bin.
    installed = [
        runtime
        for runtime in JS_RUNTIMES
        if re.search(rf"/usr/local/bin/{runtime}\b", dockerfile)
    ]

    assert installed, (
        "the backend image provides no JavaScript runtime, so yt-dlp falls back "
        f"to a restricted YouTube client; expected one of {JS_RUNTIMES}"
    )


def test_the_runtime_is_pinned_rather_than_floating():
    """`:latest` would make the image different on every rebuild, and the way
    this breaks is silent, so a rebuild that changed it would be found by
    somebody's clips being 360p rather than by anything here."""
    dockerfile = DOCKERFILE.read_text()
    copied = re.findall(r"COPY --from=(\S+)\s+/(?:deno|node|bun)\b", dockerfile)

    assert copied, "no JavaScript runtime is copied into the image"
    for image in copied:
        assert ":" in image and not image.endswith(":latest"), (
            f"{image} is not pinned to a version"
        )


def test_the_downloader_lets_ytdlp_fetch_the_challenge_solver():
    """The other half of running YouTube's JavaScript, and the one not in the
    image at all.

    A runtime with nothing to run gets you no further: the solver yt-dlp
    executes ships separately and is not fetched unless asked. Without it the
    URL signature is never solved, the downloader is handed unsigned URLs, and
    every one returns 403 - *after* extraction has apparently succeeded, which
    is what made this so hard to read. Verified against production: deno alone
    still 403s, and this turns the same request into a completed download.

    Read as text because the options are built inside the download call and
    there is nothing to import; the Dockerfile above is read the same way.
    """
    source = DOWNLOADER.read_text()

    assert "remote_components" in source, (
        "yt-dlp is not allowed to fetch its challenge solver, so YouTube URLs "
        "will be unsigned and every download will 403"
    )
    assert "ejs" in source
