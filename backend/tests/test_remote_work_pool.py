"""Work that waits on somebody else's machine must not sit in the pool that
does this machine's work.

``worker.run_in_thread`` has four slots and they are this box's capacity for
ffmpeg, scene detection and Whisper. A fifth piece of that work queueing is the
point of the bound.

An OpenAI request, a yt-dlp download and a TTS synthesis are not that. They do
no work here at all: they start, they wait for an answer, they finish. How many
are in flight has nothing to do with how many cores are free, and parked in the
four-slot pool they read as busy anyway - so four jobs analysing their
transcripts, each a call that can run for a minute, leave nothing for anybody
else's encoding. With four in flight - a 20 s stand-in for an analysis of an
hour of transcript - an unrelated render waited 19.80 s for a slot; through
``run_remote_in_thread`` it waited 0.00 s.

This is the same argument the GPU lock makes for waiting as a coroutine rather
than on a thread, and the same one ``storage.upload_in_thread`` makes for
keeping a network transfer out of this pool. These tests pin it: the remote
seam runs off the loop and is not bounded by the four slots, a queue of remote
calls leaves the CPU pool free, a whole pipeline run sends its download and its
analysis one way and its ffmpeg the other, and no module under ``app/`` hands a
remote call to ``run_in_thread``.
"""

import ast
import asyncio
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import worker
from app.event_bus import event_bus
from app.job_repository import create_job, get_job
from app.models import ClipSuggestion, Transcript, TranscriptSegment, Word
from app.services.pipeline import PipelineDeps, run_pipeline

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

# The calls that finish when somebody else's machine answers. Handing one of
# these to the four-slot pool is the mistake this file exists to prevent.
REMOTE_CALLS = {
    "analyze_transcript",
    "analyze_scenes",
    "analyze_story",
    "download_video",
    "get_video_metadata",
    "translate_transcript",
    "generate_social_caption",
    "generate_speech",
}


# ---------- the seam itself ----------

@pytest.mark.asyncio
async def test_a_remote_call_runs_off_the_event_loop():
    loop_thread = threading.current_thread().name
    ran_on = await worker.run_remote_in_thread(
        lambda: threading.current_thread().name
    )
    assert ran_on != loop_thread


@pytest.mark.asyncio
async def test_a_remote_call_returns_what_the_function_returned():
    assert await worker.run_remote_in_thread(pow, 2, 10) == 1024


@pytest.mark.asyncio
async def test_more_remote_calls_can_be_in_flight_than_the_cpu_pool_has_slots():
    """Eight waits overlap; eight pieces of CPU work do not.

    The bound on the CPU pool is deliberate - it is what stops five ffmpeg runs
    fighting over four cores' worth of capacity. A wait has no such cost, and
    holding one of those slots to do nothing is the whole bug.
    """
    started = asyncio.Semaphore(0)
    release = threading.Event()
    peak = 0
    live = 0
    guard = threading.Lock()

    def wait_for_release():
        nonlocal peak, live
        with guard:
            live += 1
            peak = max(peak, live)
        started.release()
        release.wait(5)
        with guard:
            live -= 1

    calls = [asyncio.create_task(worker.run_remote_in_thread(wait_for_release))
             for _ in range(8)]
    for _ in range(8):
        await asyncio.wait_for(started.acquire(), 5)
    release.set()
    await asyncio.gather(*calls)

    assert peak == 8, f"only {peak} of the 8 remote calls were in flight at once"


@pytest.mark.asyncio
async def test_a_queue_of_remote_calls_leaves_the_cpu_pool_free():
    """Four waits in flight, and a render still gets a slot straight away.

    Four is the size of the pool, so this is exactly the case where the old
    arrangement had nothing left: every slot held by a call doing nothing.
    """
    release = threading.Event()
    claimed = asyncio.Semaphore(0)

    def wait_for_release():
        claimed.release()
        release.wait(5)

    waits = [asyncio.create_task(worker.run_remote_in_thread(wait_for_release))
             for _ in range(4)]
    for _ in range(4):
        await asyncio.wait_for(claimed.acquire(), 5)

    started = time.monotonic()
    got_a_slot = await asyncio.wait_for(
        worker.run_in_thread(lambda: time.monotonic()), 5
    )
    release.set()
    await asyncio.gather(*waits)

    assert got_a_slot - started < 1.0, "the render queued behind the waiting calls"


# ---------- the pipeline sends each kind of work the right way ----------

class _RecordingPools:
    """Two stand-in pools that record what was handed to which."""

    def __init__(self):
        self.cpu: list[str] = []
        self.remote: list[str] = []

    async def run_in_thread(self, func, *args, **kwargs):
        self.cpu.append(getattr(func, "__name__", repr(func)))
        return func(*args)

    async def run_remote_in_thread(self, func, *args):
        self.remote.append(getattr(func, "__name__", repr(func)))
        return func(*args)

    async def run_transcription_in_thread(
        self, func, *args, check_cancelled=None, on_queued=None, on_started=None
    ):
        if check_cancelled is not None:
            check_cancelled()
        if on_started is not None:
            await on_started()
        self.cpu.append(getattr(func, "__name__", repr(func)))
        return func(*args)


class _FakeDownloader:
    def download_video(self, url, output_path, job_id):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"fake-video-bytes")
        return output_path, "Fake Title", len(b"fake-video-bytes")


class _FakeTranscriber:
    def transcribe(self, video_path, job_dir):
        assert Path(video_path).exists(), f"source video missing: {video_path}"
        words = [Word(start=0.0, end=1.0, text="Hello")]
        seg = TranscriptSegment(start=0.0, end=1.0, text="Hello", words=words)
        return Transcript(duration=1.0, segments=[seg], language="en")


class _FakeAnalyzer:
    def analyze_transcript(self, transcript, system_prompt, min_dur, max_dur, user_prompt):
        return [
            ClipSuggestion(
                start_time=0.0,
                end_time=1.0,
                title="Only Clip",
                description="One",
                virality_score=8,
                reasoning="Snappy",
            )
        ]


class _FakeFfmpeg:
    def __init__(self, name):
        self.name = name

    def _touch(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.name.encode())
        return path

    def crop_range_to_vertical(self, source, start, end, output):
        assert Path(source).exists()
        return self._touch(output)

    def write_frame_thumbnail(self, video_path, timestamp, output_path, width=480):
        # ffmpeg cannot cut a still out of a file that is not there.
        assert Path(video_path).exists(), f"no video to cut a still from: {video_path}"
        return self._touch(Path(output_path))

    def burn_captions(self, video_path, words, output_path, caption_style):
        assert Path(video_path).exists()
        return self._touch(output_path)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        assert Path(input_path).exists()
        return self._touch(output_path)


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_run_sends_its_waiting_one_way_and_its_encoding_the_other(
    db, tmp_path
):
    """The download and the analysis wait on somebody else; the rest is ffmpeg."""
    from app.db_models import User
    from app.services.storage import get_storage_backend
    from tests.conftest import TestSessionLocal

    user = User(
        id="pool-user",
        email="pool@test.com",
        name="Pool User",
        google_id="google-pool",
        role="approved",
    )
    db.add(user)
    await db.commit()

    job_id = "pool-job"
    await create_job(
        db,
        job_id=job_id,
        user_id=user.id,
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
    )
    await db.commit()

    pools = _RecordingPools()
    deps = PipelineDeps(
        downloader=_FakeDownloader(),
        transcriber=_FakeTranscriber(),
        analyzer=_FakeAnalyzer(),
        cropper=_FakeFfmpeg("cropper"),
        captioner=_FakeFfmpeg("captioner"),
        audio_mixer=SimpleNamespace(),
        overlay=SimpleNamespace(),
        exporter=_FakeFfmpeg("exporter"),
        merger=SimpleNamespace(),
        thumbnailer=_FakeFfmpeg("thumbnailer"),
        run_in_thread=pools.run_in_thread,
        run_remote_in_thread=pools.run_remote_in_thread,
        run_transcription_in_thread=pools.run_transcription_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=TestSessionLocal,
        publish=event_bus.publish,
        data_dir=tmp_path,
    )

    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    loaded = await get_job(db, job_id)
    assert loaded.status == "complete", f"pipeline failed: {loaded.error}"

    assert pools.remote == ["download_video", "analyze_transcript"]
    assert "download_video" not in pools.cpu
    assert "analyze_transcript" not in pools.cpu
    # The encoding still belongs to the bounded pool - this must not have
    # loosened the thing the bound is actually for.
    assert "crop_range_to_vertical" in pools.cpu
    assert "burn_captions" in pools.cpu
    assert "export_for_platform" in pools.cpu
    assert "transcribe" in pools.cpu


# ---------- the static guard ----------

def _threaded_calls(tree: ast.AST) -> list[tuple[str, ast.expr, int]]:
    """Every ``...run_in_thread(func, ...)`` call, as (pool name, func, line)."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else None
        )
        if name in ("run_in_thread", "run_remote_in_thread"):
            found.append((name, node.args[0], node.lineno))
    return found


def _dotted_tail(node: ast.expr) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def test_no_module_hands_a_remote_call_to_the_cpu_pool():
    """A grep-proof version of the rule, so the next one added is caught too.

    The mistake is invisible at runtime - the call works, it just occupies a
    slot ffmpeg needed - so it cannot be found by a test that only watches
    behaviour. It is a one-word difference at the call site, which is exactly
    what an AST walk is good at.
    """
    offenders = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for pool, arg, line in _threaded_calls(tree):
            if pool == "run_in_thread" and _dotted_tail(arg) in REMOTE_CALLS:
                offenders.append(
                    f"{path.relative_to(APP_ROOT.parent)}:{line} "
                    f"hands {_dotted_tail(arg)} to run_in_thread"
                )

    assert not offenders, (
        "these calls wait on somebody else's machine and must use "
        "worker.run_remote_in_thread:\n  " + "\n  ".join(offenders)
    )


def test_every_remote_call_is_actually_reached_through_the_remote_pool():
    """The guard above only bites on names it can see being threaded.

    A name that has quietly gone away - a service renamed, an endpoint deleted -
    leaves the set above claiming to cover something that no longer exists,
    which reads as coverage and is not. So every name in it must still be
    handed to the remote pool somewhere.
    """
    threaded_remotely = set()
    for path in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for pool, arg, _ in _threaded_calls(tree):
            if pool == "run_remote_in_thread":
                threaded_remotely.add(_dotted_tail(arg))

    assert REMOTE_CALLS <= threaded_remotely, (
        "named as remote work but never threaded that way: "
        f"{sorted(REMOTE_CALLS - threaded_remotely)}"
    )
