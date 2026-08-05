import asyncio
from concurrent.futures import ThreadPoolExecutor

# Thread pool for CPU-bound operations (ffmpeg, scene detection, etc.)
# Can run multiple operations in parallel without issues
_executor = ThreadPoolExecutor(max_workers=4)

# Serialises GPU transcription. Concurrent Whisper runs cause CUDA errors,
# memory conflicts and crashes, so only one may use the GPU at a time.
#
# This is an asyncio lock rather than a threading one so that WAITING for the
# GPU costs nothing but a coroutine. Held on the thread side, a queued job would
# occupy one of the four pool slots while doing no work at all, and enough
# queued transcriptions would stall every other CPU-bound stage - extraction,
# cropping, captioning, export, scene detection, TTS, translation - for
# unrelated jobs and unrelated users.
#
# The lock is created on first use rather than at import, because an
# asyncio.Lock binds to the loop that first awaits it and refuses any other.
# Production has a single loop, so this resolves once; tests get a fresh loop
# each, and would otherwise inherit a lock bound to a loop that has closed.
_transcription_lock: asyncio.Lock | None = None
_transcription_lock_loop: asyncio.AbstractEventLoop | None = None

# Everyone holding or waiting for the GPU, so a job can tell whether it is about
# to queue. See run_transcription_in_thread.
_gpu_contenders = 0


def _gpu_lock() -> asyncio.Lock:
    global _transcription_lock, _transcription_lock_loop

    loop = asyncio.get_running_loop()
    if _transcription_lock is None or _transcription_lock_loop is not loop:
        _transcription_lock = asyncio.Lock()
        _transcription_lock_loop = loop
    return _transcription_lock


async def run_in_thread(func, *args):
    """Run a blocking function in the thread pool."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, func, *args)


async def run_remote_in_thread(func, *args):
    """Run a blocking call that spends its time waiting on somebody else's machine.

    Two different things get handed to a thread here and they want different
    pools. ``run_in_thread`` is for work this machine does - ffmpeg, scene
    detection, Whisper - and its four slots are the machine's own capacity, so
    a fifth piece of work queues on purpose. This one is for a call that does no
    work at all while it runs: an OpenAI request, a yt-dlp download, a TTS
    synthesis. Those finish when the far end answers, and how many are in flight
    has nothing to do with how many cores are free.

    Parked in the four-slot pool they read as busy anyway, and enough of them
    stall every other job's encoding: with four calls in flight - a 20 s
    stand-in for an analysis of an hour of transcript - an unrelated render
    waited 19.80 s for a slot against 0.00 s here. Four is the size of the
    pool, so a batch of four jobs analysing was the whole of it.
    That is the same argument the GPU lock above makes for waiting as a
    coroutine rather than on a thread, and the same argument
    ``storage.upload_in_thread`` makes for keeping a network transfer out of
    this pool.

    ``asyncio.to_thread``'s pool grows to meet demand, which is what a wait
    wants.
    """
    return await asyncio.to_thread(func, *args)


async def run_transcription_in_thread(
    func, *args, check_cancelled=None, on_queued=None, on_started=None
):
    """Run GPU transcription in thread pool with exclusive GPU lock.

    The GPU is claimed before a thread is taken, so a job waiting its turn holds
    nothing but a coroutine and the pool stays free for other work.

    ``check_cancelled`` runs once the GPU is ours but before any work starts, so
    a job cancelled while queued drops out instead of burning a GPU slot on a
    result nobody wants.

    ``on_queued`` fires only when the GPU is already busy, and ``on_started``
    when it becomes ours. A caller can use the pair to tell a user that they are
    waiting rather than working - a distinction that is invisible from the
    outside, because both look like a long silence.
    """
    global _gpu_contenders

    # Counting everyone in this region, rather than asking whether the lock is
    # held, is what makes the notice exact. lock.locked() is a snapshot: between
    # one holder releasing and the next waiter waking it reads free, so a job
    # could skip the notice and then queue behind that waiter anyway - sitting
    # silently while the page still showed the previous stage.
    _gpu_contenders += 1
    settled = False
    lock = _gpu_lock()

    def _release() -> None:
        # The lock and the tally are given up together. Dropping out of the
        # count first would let the next job see an empty queue while a thread
        # still held the GPU, and skip the notice it needs.
        global _gpu_contenders
        _gpu_contenders -= 1
        lock.release()

    try:
        # Anyone else here means we are about to wait for them. A job that does
        # not wait must not claim it did, or an idle GPU looks busy.
        if _gpu_contenders > 1 and on_queued is not None:
            await on_queued()

        await lock.acquire()
        try:
            if check_cancelled is not None:
                check_cancelled()
            if on_started is not None:
                await on_started()

            loop = asyncio.get_event_loop()

            # Submitted to the executor directly, rather than through
            # run_in_executor, to get the future that tracks the THREAD. The
            # asyncio wrapper is marked cancelled the moment this task is,
            # while the thread carries on regardless - so a release tied to it
            # would free the GPU with Whisper still running on it.
            #
            # Nothing can interrupt a thread mid-Whisper, and once a task is
            # cancelled every further await in it raises immediately, so it
            # cannot wait the thread out either. Releasing from the thread's
            # own completion is the only point that means what it says.
            work = _executor.submit(func, *args)
            work.add_done_callback(lambda _: loop.call_soon_threadsafe(_release))
            settled = True

            return await asyncio.wrap_future(work)
        except BaseException:
            if not settled:
                lock.release()
            raise
    finally:
        if not settled:
            _gpu_contenders -= 1
