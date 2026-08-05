"""Scene detection using PySceneDetect.

Provides two detection methods:
- adaptive: AdaptiveDetector (good for most content, handles gradual changes)
- content: ContentDetector (better for hard cuts)
"""

import asyncio
import logging
import subprocess
from pathlib import Path

from scenedetect import detect, AdaptiveDetector, ContentDetector

from app.services import storage_keys
from app.services.storage import upload_in_thread

logger = logging.getLogger(__name__)


def detect_scenes(
    video_path: Path,
    method: str = "adaptive",
    threshold: float | None = None,
    min_scene_len: int = 15,
) -> list[dict]:
    """Detect scene boundaries in a video.

    Args:
        video_path: Path to the source video file.
        method: Detection method — 'adaptive' or 'content'.
        threshold: Detection sensitivity. Defaults depend on method
                   (3.0 for adaptive, 27.0 for content).
        min_scene_len: Minimum scene length in frames.

    Returns:
        List of scene dicts with index, start_time, end_time, duration.

    Raises:
        FileNotFoundError: If video_path does not exist.
        ValueError: If method is not 'adaptive' or 'content'.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Source video not found: {video_path}")

    if method not in ("adaptive", "content"):
        raise ValueError(f"method must be 'adaptive' or 'content', got '{method}'")

    if method == "adaptive":
        detector = AdaptiveDetector(
            adaptive_threshold=threshold if threshold is not None else 3.0,
            min_scene_len=min_scene_len,
        )
    else:
        detector = ContentDetector(
            threshold=threshold if threshold is not None else 27.0,
            min_scene_len=min_scene_len,
        )

    scene_list = detect(str(video_path), detector)

    scenes = []
    for i, (start, end) in enumerate(scene_list):
        start_sec = start.get_seconds()
        end_sec = end.get_seconds()
        scenes.append({
            "index": i,
            "start_time": round(start_sec, 3),
            "end_time": round(end_sec, 3),
            "duration": round(end_sec - start_sec, 3),
        })

    return scenes


# A scene thumbnail is only ever looked at in the scene picker's grid, where a
# cell is around 160-320 px across. Written at the source's own resolution it
# was a full 1920x1080 JPEG - about half a megabyte each, and a detected hour of
# video runs to hundreds of scenes, so the picker pulled well over a hundred
# megabytes down to draw postage stamps. The width cap is `min(480,iw)` so a
# source narrower than the cap is left alone rather than blown up, and the
# height is `-2` so it follows the aspect ratio and stays even, which the JPEG
# encoder needs for 4:2:0 chroma.
THUMB_WIDTH = 480

# The quality scale is 2-31, lower being better. 2 is near-lossless and pointless
# on an image about to be drawn a quarter of its size; 4 is visually the same
# here and materially smaller.
THUMB_QUALITY = "4"

# How many thumbnails are cut at once. The extraction is one short ffmpeg run
# per scene - a seek and a single frame decode - and running them one after the
# other left the process spawn and the seek entirely serial. The bound is the
# CPU pool's own width, so a fan-out over hundreds of scenes cannot queue up
# hundreds of concurrent uploads behind it either.
THUMB_CONCURRENCY = 4


def build_thumbnail_command(
    video_path: Path, timestamp: float, output_path: Path
) -> list[str]:
    """Build the ffmpeg argv that cuts one scene thumbnail.

    Pure. ``-ss`` sits before ``-i`` so ffmpeg seeks to the nearest keyframe
    rather than decoding up to the timestamp.
    """
    return [
        "ffmpeg", "-y",
        "-ss", str(timestamp),
        "-i", str(video_path),
        "-frames:v", "1",
        "-an",
        "-vf", f"scale='min({THUMB_WIDTH},iw)':-2",
        "-q:v", THUMB_QUALITY,
        str(output_path),
    ]


def extract_scene_thumbnail(
    video_path: Path, timestamp: float, output_path: Path
) -> None:
    """Extract a single frame from a video at the given timestamp.

    Args:
        video_path: Path to the source video.
        timestamp: Time in seconds to extract the frame.
        output_path: Where to save the thumbnail JPEG.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        build_thumbnail_command(video_path, timestamp, output_path),
        check=True,
        capture_output=True,
    )


async def write_scene_thumbnails(
    video_path: Path,
    scenes: list[dict],
    scenes_dir: Path,
    job_id: str,
    *,
    run_in_thread,
    storage,
) -> None:
    """Cut and store one thumbnail per scene, several at a time.

    The one home for a job's scene thumbnails, shared by the pipeline's scene
    stage and the detect-scenes endpoint, so the two cannot end up writing
    different pictures under the same names.

    A thumbnail is decoration: a scene that fails to yield one is left without
    one and the rest carry on, which is what the listing endpoint already
    expects.
    """
    if not scenes:
        return
    scenes_dir.mkdir(parents=True, exist_ok=True)
    limit = asyncio.Semaphore(THUMB_CONCURRENCY)

    async def one(index: int, scene: dict) -> None:
        async with limit:
            thumb_path = scenes_dir / f"scene_{index:03d}.jpg"
            mid = (scene["start_time"] + scene["end_time"]) / 2
            try:
                await run_in_thread(extract_scene_thumbnail, video_path, mid, thumb_path)
                await upload_in_thread(
                    storage, thumb_path, storage_keys.job_scene_thumb(job_id, index)
                )
            except Exception:
                logger.warning(
                    "Scene thumbnail %d for job %s could not be written", index, job_id
                )

    await asyncio.gather(*(one(i, scene) for i, scene in enumerate(scenes)))
