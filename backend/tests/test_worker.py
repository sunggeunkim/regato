import asyncio
import threading

import pytest

from app.services.pipeline_runner import JobCancelledError
from app.worker import run_transcription_in_thread


@pytest.mark.asyncio
async def test_cancelled_transcription_never_reaches_the_gpu():
    """A job cancelled before its GPU turn does no transcription work."""
    transcribed: list[str] = []

    def transcribe(video_path: str) -> str:
        transcribed.append(video_path)
        return "transcript"

    def check_cancelled() -> None:
        raise JobCancelledError("Job was cancelled by user")

    with pytest.raises(JobCancelledError):
        await run_transcription_in_thread(
            transcribe, "video.mp4", check_cancelled=check_cancelled
        )

    assert transcribed == []


@pytest.mark.asyncio
async def test_live_job_transcribes_and_gets_its_result_back():
    """The cancellation check must not disturb a job that is still wanted."""
    transcribed: list[str] = []

    def transcribe(video_path: str) -> str:
        transcribed.append(video_path)
        return "transcript"

    def check_cancelled() -> None:
        return None

    result = await run_transcription_in_thread(
        transcribe, "video.mp4", check_cancelled=check_cancelled
    )

    assert result == "transcript"
    assert transcribed == ["video.mp4"]


@pytest.mark.asyncio
async def test_job_cancelled_while_queued_drops_out_without_delaying_the_gpu():
    """Two users, one GPU: cancelling the queued job wastes no GPU time.

    Also pins *when* the check runs. It must happen after the queued job wins
    the GPU, not when it joins the queue, otherwise a job cancelled mid-wait
    still transcribes.
    """
    holding_gpu = threading.Event()
    let_first_finish = threading.Event()
    order: list[str] = []
    second_transcribed: list[str] = []

    def first_transcribe(video_path: str) -> str:
        holding_gpu.set()
        let_first_finish.wait(timeout=5)
        order.append("first-released-gpu")
        return "first-transcript"

    def second_transcribe(video_path: str) -> str:
        second_transcribed.append(video_path)
        return "second-transcript"

    def second_was_cancelled() -> None:
        order.append("second-checked-cancellation")
        raise JobCancelledError("cancelled while waiting for the GPU")

    first = asyncio.create_task(run_transcription_in_thread(first_transcribe, "first.mp4"))

    # Wait until the first job genuinely holds the GPU, so the second must queue.
    for _ in range(500):
        if holding_gpu.is_set():
            break
        await asyncio.sleep(0.01)
    assert holding_gpu.is_set(), "first job never reached the GPU"

    second = asyncio.create_task(
        run_transcription_in_thread(
            second_transcribe, "second.mp4", check_cancelled=second_was_cancelled
        )
    )
    # Give the second job time to reach the GPU lock and block there. Without
    # this, it has not started when the first releases, and the ordering
    # assertion below would hold even if the check ran at the wrong moment.
    await asyncio.sleep(0.2)

    let_first_finish.set()

    assert await first == "first-transcript"
    with pytest.raises(JobCancelledError):
        await second

    assert second_transcribed == []
    assert order == ["first-released-gpu", "second-checked-cancellation"]


@pytest.mark.asyncio
async def test_queued_transcriptions_do_not_starve_unrelated_work():
    """Waiting for the GPU must not hold a slot in the shared thread pool.

    The pool has four slots and serves every CPU-bound stage - extraction,
    cropping, captioning, export, scene detection, TTS, translation. If a job
    waiting its GPU turn occupies one, enough queued transcriptions stall
    unrelated work for other jobs and other users.
    """
    from app.worker import run_in_thread

    release_gpu = threading.Event()
    started = threading.Event()

    def slow_transcribe(_: str) -> str:
        started.set()
        release_gpu.wait(timeout=10)
        return "transcript"

    # One transcription holds the GPU; several more queue behind it. Together
    # they outnumber the pool.
    holder = asyncio.create_task(run_transcription_in_thread(slow_transcribe, "a.mp4"))
    assert await asyncio.to_thread(started.wait, 5), "the GPU holder never started"
    queued = [
        asyncio.create_task(run_transcription_in_thread(slow_transcribe, f"{i}.mp4"))
        for i in range(6)
    ]
    await asyncio.sleep(0.1)

    try:
        # Unrelated CPU-bound work must still get through.
        result = await asyncio.wait_for(run_in_thread(lambda: "cropped"), timeout=5)
        assert result == "cropped"
    finally:
        release_gpu.set()
        await asyncio.gather(holder, *queued)


@pytest.mark.asyncio
async def test_only_one_transcription_uses_the_gpu_at_a_time():
    """Serialisation is the whole point of the lock; moving where it is taken
    must not weaken it."""
    concurrent = 0
    peak = 0
    guard = threading.Lock()

    def transcribe(_: str) -> str:
        nonlocal concurrent, peak
        with guard:
            concurrent += 1
            peak = max(peak, concurrent)
        try:
            # Linger inside the measured region. Without this each call can
            # finish before the next starts, so peak would read 1 even for an
            # implementation that serialises nothing.
            threading.Event().wait(0.05)
            return "transcript"
        finally:
            with guard:
                concurrent -= 1

    await asyncio.gather(*(
        run_transcription_in_thread(transcribe, f"{i}.mp4") for i in range(8)
    ))

    assert peak == 1, f"{peak} transcriptions ran at once"


@pytest.mark.asyncio
async def test_a_job_that_waits_is_told_it_is_waiting_then_told_it_started():
    """A queued job must be distinguishable from a running one, and the switch
    must happen when the GPU is actually acquired - not when the request was
    made."""
    events: list[str] = []
    release = threading.Event()
    holding = threading.Event()

    def hold(_: str) -> str:
        holding.set()
        release.wait(timeout=10)
        return "transcript"

    def quick(_: str) -> str:
        return "transcript"

    holder = asyncio.create_task(run_transcription_in_thread(hold, "held.mp4"))
    assert await asyncio.to_thread(holding.wait, 5), "the GPU holder never started"

    async def on_queued() -> None:
        events.append("queued")

    async def on_started() -> None:
        events.append("started")

    waiter = asyncio.create_task(run_transcription_in_thread(
        quick, "waits.mp4", on_queued=on_queued, on_started=on_started
    ))
    await asyncio.sleep(0.1)

    assert events == ["queued"], "the waiting job was not reported as waiting"

    release.set()
    await asyncio.gather(holder, waiter)
    assert events == ["queued", "started"]


@pytest.mark.asyncio
async def test_a_job_that_never_waits_is_not_reported_as_waiting():
    """A spurious waiting state is worse than none: it would make an idle GPU
    look busy."""
    events: list[str] = []

    async def on_queued() -> None:
        events.append("queued")

    async def on_started() -> None:
        events.append("started")

    await run_transcription_in_thread(
        lambda _: "transcript", "free.mp4",
        on_queued=on_queued, on_started=on_started,
    )

    assert events == ["started"]


@pytest.mark.asyncio
async def test_the_gpu_is_not_released_while_a_cancelled_thread_still_runs():
    """A thread cannot be interrupted. If cancelling the await freed the GPU,
    the next transcription would run alongside a Whisper call still using it -
    which is the corruption the lock exists to prevent."""
    running = threading.Event()
    release = threading.Event()
    overlapped = False
    first_finished = False

    def first(_: str) -> str:
        nonlocal first_finished
        running.set()
        release.wait(timeout=10)
        first_finished = True
        return "transcript"

    def second(_: str) -> str:
        nonlocal overlapped
        overlapped = not first_finished
        return "transcript"

    victim = asyncio.create_task(run_transcription_in_thread(first, "a.mp4"))
    assert await asyncio.to_thread(running.wait, 5), "the first call never started"

    victim.cancel()
    await asyncio.sleep(0.1)

    follower = asyncio.create_task(run_transcription_in_thread(second, "b.mp4"))
    await asyncio.sleep(0.1)

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await victim
    await follower

    assert not overlapped, "a transcription started while a cancelled one held the GPU"


@pytest.mark.asyncio
async def test_a_job_queued_behind_a_cancelled_one_is_still_told_it_is_waiting():
    """The cancelled caller's thread keeps the GPU, so the next job really does
    wait - and must be told so, or it sits silently while the page still shows
    the previous stage."""
    events: list[str] = []
    running = threading.Event()
    release = threading.Event()

    def hold(_: str) -> str:
        running.set()
        release.wait(timeout=10)
        return "transcript"

    async def on_queued() -> None:
        events.append("queued")

    victim = asyncio.create_task(run_transcription_in_thread(hold, "a.mp4"))
    assert await asyncio.to_thread(running.wait, 5), "the first call never started"

    victim.cancel()
    await asyncio.sleep(0.1)

    follower = asyncio.create_task(
        run_transcription_in_thread(lambda _: "transcript", "b.mp4", on_queued=on_queued)
    )
    await asyncio.sleep(0.1)

    assert events == ["queued"], "the job waiting behind a cancelled one was not told"

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await victim
    await follower
