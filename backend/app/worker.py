import asyncio
from concurrent.futures import ThreadPoolExecutor

# max_workers=1 prevents GPU contention when using CUDA for Whisper transcription.
# Multiple concurrent transcriptions on the same GPU can cause CUDA errors, memory
# conflicts, and severe slowdowns. Jobs will queue and process one at a time.
_executor = ThreadPoolExecutor(max_workers=1)


async def run_in_thread(func, *args):
    """Run a blocking function in the thread pool."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, func, *args)
