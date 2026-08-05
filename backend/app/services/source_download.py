"""One download of a video, however many jobs ask for it at the same moment.

Fetching the source is the first thing a run does and, for a long video, one of
the two things it spends real time on - an hour of 1080p is several hundred
megabytes pulled across the internet from a host that rate-limits us.

Two of this app's endpoints ask for the same video from several jobs in one
breath. ``POST /api/jobs/ab-test`` mints a job per prompt version and launches
them all at once, and ``POST /api/jobs/batch`` does the same for a list of
links that may repeat one. Each job's own stored ``source.mp4`` is filed under
its job id, so none of them can see any of the others: before this, a
three-legged A/B test downloaded the same video three times.

So a run about a video we can name either downloads it or waits for the run
that already is, and takes a copy of what that one fetched. The waiting itself
is :mod:`app.services.single_flight`'s, which is also what stops the same jobs
transcribing the same audio N times one stage later.

Sharing the bytes is safe because of what can reach here: only a job whose
source is a URL downloads anything, and the only URLs this app mints a key for
are YouTube links - public content, where the whole point of a key is that the
same link submitted twice is the same video. A source we cannot name has no
key, and a job with no key neither joins a download nor lets one join its own.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from app.services.single_flight import SingleFlight

__all__ = ["DownloadedSource", "copy_for", "one_download"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadedSource:
    """What a run that fetched a video hands to the runs that waited for it.

    ``path`` is the fetching run's own copy, which a waiter duplicates rather
    than uses: every stage after this reads the job's own ``source.mp4``, and a
    job whose source file belongs to another job would lose it the moment that
    job was deleted.

    ``title`` and ``size_bytes`` are what the download reported, carried along
    because a waiter has the same two uses for them as the fetcher - filling in
    a job title nobody typed, and saying how much came down.
    """

    path: Path
    title: str | None
    size_bytes: int


_downloads: SingleFlight[str, DownloadedSource] = SingleFlight("source video")


def one_download(
    source_key: str | None,
    *,
    on_wait: Callable[[], Awaitable[None]] | None = None,
):
    """Hold the right to download this video, or wait for whoever holds it.

    ``on_wait`` fires only when there really is another run to wait for, so the
    stage can tell somebody that the silence is somebody else's download rather
    than their own.

    A ``source_key`` of ``None`` is a video we cannot name, and gets an inert
    production: it downloads for itself and shares with nobody, which is what
    every job did before this existed.
    """
    return _downloads.one(source_key, on_wait=on_wait)


async def copy_for(shared: DownloadedSource, destination: Path) -> bool:
    """Take a run's own copy of a video another run fetched.

    A copy rather than the file itself, because every stage after the download
    reads the job's own ``source.mp4``: a job pointed at another job's file
    would lose its source the moment that job was deleted.

    ``False`` says the copy could not be made - the other job was deleted
    between the hand-off and here, the disk filled - and leaves nothing
    half-written behind. That is a miss and nothing more: the caller downloads
    for itself, which is slow but correct.
    """
    from app.services.storage import copy_in_thread

    try:
        await copy_in_thread(shared.path, destination)
    except OSError:
        logger.warning(
            "Could not copy the source video another job downloaded to %s; "
            "downloading it again",
            destination,
            exc_info=True,
        )
        destination.unlink(missing_ok=True)
        return False
    return True
