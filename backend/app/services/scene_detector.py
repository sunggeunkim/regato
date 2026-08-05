"""Scene detection using PySceneDetect.

Provides two detection methods:
- adaptive: AdaptiveDetector (good for most content, handles gradual changes)
- content: ContentDetector (better for hard cuts)
"""

import asyncio
import logging
from pathlib import Path

from scenedetect import detect, AdaptiveDetector, ContentDetector

from app.services import ffmpeg_utils, storage_keys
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


# How much of what is said during a scene stands for it. The description is a
# label - it is printed under a cell in the scene picker and handed to the model
# that chooses which scenes become clips - so it is a couple of sentences, not
# the scene's speech.
DESCRIPTION_MAX_CHARS = 200


def describe_scenes(scenes: list[dict], transcript) -> list[dict]:
    """Give every scene the words spoken during it, as its ``description``.

    The one home for that answer. It used to be written out three times - in the
    pipeline's scene stage, in the detect-scenes endpoint and again inside
    ``analyzer.analyze_scenes``, which recomputed for its prompt the very text
    the scenes it was handed already carried - and each copy was a scan of every
    transcript segment per scene. A detected hour of video runs to thousands of
    scenes against a thousand segments of speech, so that is millions of
    comparisons, twice per scene-mode run and once more on every detect-scenes
    request, on the event loop both times.

    Both lists are in time order, so one walk over each is enough: a segment
    that has already finished before this scene starts has finished before every
    later scene starts too, so the segment pointer only ever moves forward. The
    scenes are visited in start-time order for that to hold, and the segments
    are sorted so the walk can stop at the first one that begins after the scene
    ends.

    ``transcript`` may be ``None`` - a job whose video has not been transcribed
    yet still has scenes, and they are simply left without a description.
    Mutates the dicts in place and returns them, for the caller that wants both.
    """
    for scene in scenes:
        scene["description"] = ""
    if transcript is None:
        return scenes

    segments = sorted(transcript.segments, key=lambda seg: seg.start)
    in_time_order = sorted(range(len(scenes)), key=lambda i: scenes[i]["start_time"])

    first_unfinished = 0
    for i in in_time_order:
        scene = scenes[i]
        start, end = scene["start_time"], scene["end_time"]
        while (
            first_unfinished < len(segments)
            and segments[first_unfinished].end <= start
        ):
            first_unfinished += 1

        parts: list[str] = []
        length = 0
        j = first_unfinished
        while j < len(segments) and segments[j].start < end:
            seg = segments[j]
            if seg.end > start:
                text = seg.text.strip()
                if text:
                    parts.append(text)
                    # Enough to fill the label; the rest would be truncated away.
                    length += len(text) + 1
                    if length > DESCRIPTION_MAX_CHARS:
                        break
            j += 1
        scene["description"] = " ".join(parts)[:DESCRIPTION_MAX_CHARS]

    return scenes


# A scene thumbnail is only ever looked at in the scene picker's grid, where a
# cell is around 160-320 px across. Written at the source's own resolution it
# was a full 1920x1080 JPEG - about half a megabyte each, and a detected hour of
# video runs to hundreds of scenes, so the picker pulled well over a hundred
# megabytes down to draw postage stamps. The cap and the quality live in
# ffmpeg_utils, because a clip's poster is the same picture cut for the same
# reason and two homes for that answer is how the two end up disagreeing.
THUMB_WIDTH = ffmpeg_utils.THUMB_WIDTH
THUMB_QUALITY = ffmpeg_utils.THUMB_QUALITY

# How many thumbnails are cut at once. The extraction is one short ffmpeg run
# per scene - a seek and a single frame decode - and running them one after the
# other left the process spawn and the seek entirely serial. The bound is the
# CPU pool's own width, so a fan-out over hundreds of scenes cannot queue up
# hundreds of concurrent uploads behind it either.
THUMB_CONCURRENCY = 4


def build_thumbnail_command(
    video_path: Path, timestamp: float, output_path: Path
) -> list[str]:
    """Build the ffmpeg argv that cuts one scene thumbnail."""
    return ffmpeg_utils.build_frame_thumbnail_command(
        video_path, timestamp, output_path, THUMB_WIDTH
    )


def extract_scene_thumbnail(
    video_path: Path, timestamp: float, output_path: Path
) -> None:
    """Extract a single frame from a video at the given timestamp.

    Args:
        video_path: Path to the source video.
        timestamp: Time in seconds to extract the frame.
        output_path: Where to save the thumbnail JPEG.
    """
    ffmpeg_utils.write_frame_thumbnail(video_path, timestamp, output_path, THUMB_WIDTH)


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
