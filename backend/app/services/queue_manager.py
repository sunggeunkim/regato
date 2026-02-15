import asyncio
from datetime import datetime, timezone

_queue: asyncio.PriorityQueue | None = None


def get_queue() -> asyncio.PriorityQueue:
    global _queue
    if _queue is None:
        _queue = asyncio.PriorityQueue()
    return _queue


async def enqueue_job(job_id: str, priority: int = 0, scheduled_at: datetime | None = None):
    """Add a job to the processing queue."""
    q = get_queue()
    # Lower priority number = higher priority
    await q.put((-priority, scheduled_at or datetime.now(timezone.utc), job_id))


async def dequeue_job() -> str | None:
    """Get the next job to process."""
    q = get_queue()
    if q.empty():
        return None
    _, scheduled_at, job_id = await q.get()
    now = datetime.now(timezone.utc)
    if scheduled_at > now:
        # Put it back if not ready yet
        await q.put((0, scheduled_at, job_id))
        return None
    return job_id
