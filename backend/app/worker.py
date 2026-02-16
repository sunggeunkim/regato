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


async def run_transcription_in_thread(func, *args):
    """Run GPU transcription in thread pool with exclusive GPU lock."""
    def locked_func(*args):
        with _transcription_lock:
            return func(*args)

    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, locked_func, *args)
