"""Scene detection using PySceneDetect.

Provides two detection methods:
- adaptive: AdaptiveDetector (good for most content, handles gradual changes)
- content: ContentDetector (better for hard cuts)
"""

import subprocess
from pathlib import Path

from scenedetect import detect, AdaptiveDetector, ContentDetector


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
        [
            "ffmpeg", "-y",
            "-ss", str(timestamp),
            "-i", str(video_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(output_path),
        ],
        check=True,
        capture_output=True,
    )
