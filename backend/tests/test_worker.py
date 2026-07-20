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
