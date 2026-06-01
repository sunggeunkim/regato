import pytest

from app.services.pipeline_runner import JobCancelledError, ProgressReporter, Stage, run_stages


class RecordingStage:
    """Test double: records when run() is called."""

    def __init__(self, name: str, recorder: list[str]):
        self.name = name
        self._recorder = recorder

    async def run(self, ctx) -> None:
        self._recorder.append(self.name)


@pytest.mark.asyncio
async def test_run_stages_runs_each_stage_in_order():
    recorder: list[str] = []
    stages: list[Stage] = [
        RecordingStage("download", recorder),
        RecordingStage("transcribe", recorder),
        RecordingStage("analyze", recorder),
    ]

    await run_stages(stages, ctx=object())

    assert recorder == ["download", "transcribe", "analyze"]


@pytest.mark.asyncio
async def test_run_stages_checks_cancellation_between_stages():
    """Cancellation requested mid-run halts before the next stage."""
    recorder: list[str] = []
    cancelled = {"after": 1}  # cancel after the first stage has recorded

    def check_cancelled() -> None:
        if len(recorder) >= cancelled["after"]:
            raise JobCancelledError("cancelled by user")

    stages: list[Stage] = [
        RecordingStage("download", recorder),
        RecordingStage("transcribe", recorder),
        RecordingStage("analyze", recorder),
    ]

    with pytest.raises(JobCancelledError):
        await run_stages(stages, ctx=object(), check_cancelled=check_cancelled)

    assert recorder == ["download"]


@pytest.mark.asyncio
async def test_progress_reporter_progress_publishes_event_and_saves_job():
    """ProgressReporter.progress() collapses the dual emit+save pattern."""
    published: list[tuple] = []
    saved: list[tuple] = []

    def publish(job_id, event, data):
        published.append((job_id, event, data))

    async def save(job_id, **kwargs):
        saved.append((job_id, kwargs))

    reporter = ProgressReporter("job-1", publish=publish, save=save)
    await reporter.progress(step="download", percent=50, message="Half done")

    assert published == [
        ("job-1", "progress", {"step": "download", "percent": 50, "message": "Half done"})
    ]
    assert saved == [
        ("job-1", {"progress_percent": 50, "progress_message": "Half done"})
    ]
