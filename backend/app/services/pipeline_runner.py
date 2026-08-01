import logging
import time
from typing import Any, Awaitable, Callable, Protocol

logger = logging.getLogger(__name__)


class JobCancelledError(Exception):
    """Raised when a job has been cancelled by the user."""


class Stage(Protocol):
    name: str

    async def run(self, ctx) -> None: ...


def _noop_cancel_check() -> None:
    return None


async def run_stages(
    stages: list[Stage],
    ctx,
    *,
    check_cancelled: Callable[[], None] = _noop_cancel_check,
    on_stage_finished: Callable[[str, float], Awaitable[None]] | None = None,
) -> None:
    """Run each stage in turn, reporting how long each one took.

    ``on_stage_finished`` fires whether the stage succeeded or raised, because a
    job that failed is exactly when the timings are most worth having: they say
    how far it got and where the time went. A callback that itself fails is
    logged and swallowed: timings are instrumentation and must never change the
    outcome of the thing they measure.
    """
    for stage in stages:
        check_cancelled()
        started = time.monotonic()
        try:
            await stage.run(ctx)
        finally:
            if on_stage_finished is not None:
                elapsed = time.monotonic() - started
                try:
                    await on_stage_finished(stage.name, elapsed)
                except Exception:
                    logger.exception(
                        "Failed to record the timing for stage %s", stage.name
                    )


class ProgressReporter:
    """One seam for the dual emit-to-event-bus + save-to-db pattern.

    Why: the old pipeline open-coded ~60 emit/save pairs inline. Centralising
    here means a future change (e.g., add a webhook fanout) edits one place.
    """

    def __init__(
        self,
        job_id: str,
        *,
        publish: Callable[[str, str, dict], None],
        save: Callable[..., Awaitable[None]],
    ):
        self._job_id = job_id
        self._publish = publish
        self._save = save

    async def progress(self, *, step: str, percent: int, message: str) -> None:
        await self._save(
            self._job_id,
            progress_percent=percent,
            progress_message=message,
        )
        self._publish(
            self._job_id,
            "progress",
            {"step": step, "percent": percent, "message": message},
        )

    async def set_status(self, status: str, **extras: Any) -> None:
        await self._save(self._job_id, status=status, **extras)

    def emit(self, event: str, data: dict) -> None:
        self._publish(self._job_id, event, data)
