"""One run produces a thing; everyone else asking for it waits on that one.

Two of this app's slowest steps - transcribing a video and downloading one -
are things several jobs can want at exactly the same moment. A batch and an
A/B test mint their jobs in one request and launch them in the same instant,
so every one of them looks for a stored copy, every one of them misses, and
without something to hold them together every one of them does the whole
expensive thing to identical bytes.

This module is that something, and it is deliberately not about transcripts or
about videos: it is the *shape* of the answer. A caller keeps a
:class:`SingleFlight` for the one kind of thing it makes, keyed however that
thing is identified. The first run through a key claims the right to produce
it; anything else arriving while that is in flight waits for the result rather
than starting its own.

Both of the subtle parts live here rather than in each caller, because they are
the sort of thing two copies end up disagreeing about:

- The claim is registered with no ``await`` between the look and the claim, so
  two runs cannot both come away believing they are the producer.
- The wait is shielded, so a job cancelled while waiting takes itself out
  without cancelling the production everybody else is waiting on.

Nothing here raises at the caller. A production that ends without a value - it
failed, or was cancelled - simply releases its waiters to produce for
themselves, which is slow but correct.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Awaitable, Callable, Generic, Hashable, TypeVar

logger = logging.getLogger(__name__)

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class Production(Generic[V]):
    """One run's part in making sure a thing is made once, not N times.

    ``ready`` is what another run produced while this one waited, or ``None``
    when this run is the one that has to produce it. A producer hands what it
    made back with :meth:`produced`; leaving the block without doing so says
    the run did not manage it, and releases anyone waiting to try for
    themselves.
    """

    def __init__(
        self,
        ready: V | None = None,
        future: "asyncio.Future[V | None] | None" = None,
    ) -> None:
        self.ready = ready
        self._future = future

    @property
    def is_producer(self) -> bool:
        return self._future is not None

    def produced(self, value: V) -> None:
        if self._future is not None and not self._future.done():
            self._future.set_result(value)


class SingleFlight(Generic[K, V]):
    """The productions of one kind of thing that are in flight right now.

    In process, like the GPU lock, the event bus and the live-pipeline
    registry - which is how this app runs. A second process would produce a
    second copy, and whatever store the thing is filed in has to settle that
    case on its own terms anyway.

    ``what`` is the thing being made, in ordinary words, and is only ever used
    to say which production failed.
    """

    def __init__(self, what: str) -> None:
        self.what = what
        self.pending: dict[K, "asyncio.Future[V | None]"] = {}

    @asynccontextmanager
    async def one(
        self,
        key: K | None,
        *,
        on_wait: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncIterator[Production[V]]:
        """Hold the right to produce this, or wait for whoever holds it.

        ``on_wait`` fires only when there really is another run to wait for, so
        a caller can tell a wait apart from work of its own.

        A key of ``None`` - a thing we cannot name, or a run told to ignore
        whatever else exists - neither joins nor shares, and gets an inert
        production.
        """
        if key is None:
            yield Production()
            return

        # Looping because a production that ends without a value releases its
        # waiters to produce one themselves, and by then a different run may
        # have started one. Each turn waits for a whole attempt, so this cannot
        # spin.
        waited = False
        loop = asyncio.get_running_loop()
        while True:
            pending = self.pending.get(key)
            # A future belongs to the loop that made it, and awaiting one from
            # another loop never returns. Production has a single loop so this
            # cannot happen there; a test suite has one per test, and an entry
            # left behind by a previous loop would hang the next run rather
            # than fail it.
            if pending is not None and pending.get_loop() is not loop:
                self.pending.pop(key, None)
                pending = None
            if pending is None:
                break
            if on_wait is not None and not waited:
                waited = True
                await on_wait()
            ready = None
            try:
                # Shielded: a job cancelled while waiting must take itself out
                # of the queue without cancelling the run everybody else is
                # waiting on.
                ready = await asyncio.shield(pending)
            except Exception:  # noqa: BLE001 - see the module docstring
                logger.exception(
                    "The run producing a %s for %s failed; doing it here instead",
                    self.what,
                    key,
                )
            if ready is not None:
                yield Production(ready=ready)
                return

        # Registered with no await between the look and the claim, so two runs
        # cannot both come away believing they are the producer.
        future: "asyncio.Future[V | None]" = loop.create_future()
        self.pending[key] = future
        try:
            yield Production(future=future)
        finally:
            # Taken out of the registry before the answer lands, so nobody can
            # join a production that has already ended.
            self.pending.pop(key, None)
            if not future.done():
                future.set_result(None)
