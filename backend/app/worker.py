import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

# Thread pool for CPU-bound operations (ffmpeg, scene detection, etc.)
# Can run multiple operations in parallel without issues
_executor = ThreadPoolExecutor(max_workers=4)

# Lock for GPU transcription to prevent concurrent Whisper model usage
# Multiple concurrent GPU transcriptions cause CUDA errors, memory conflicts,
# and crashes. This lock ensures only one transcription uses the GPU at a time.
_transcription_lock = Lock()


async def run_in_thread(func, *args):
    """Run a blocking function in the thread pool."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, func, *args)


async def run_transcription_in_thread(func, *args, check_cancelled=None):
    """Run GPU transcription in thread pool with exclusive GPU lock.

    ``check_cancelled`` runs once the GPU is ours but before any work starts,
    so a job cancelled while queued behind another transcription drops out
    instead of burning a GPU slot on a result nobody wants. Waiting happens
    inside the worker thread, so this is the first moment a queued job can
    observe that it was cancelled.
    """
    def locked_func(*args):
        with _transcription_lock:
            if check_cancelled is not None:
                check_cancelled()
            return func(*args)

    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, locked_func, *args)
