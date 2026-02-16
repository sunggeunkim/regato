# Research: Scene Detection and LLM-Based Scene Selection

## Summary

Scene detection identifies visual boundaries (shot changes) in a video. The current implementation uses ffmpeg's `select` filter, which is fast but limited. Upgrading to PySceneDetect's `AdaptiveDetector` will provide more accurate results with better handling of camera motion, and the library integrates cleanly with the existing Python codebase.

## Current Implementation

The existing `scene_detector.py` uses ffmpeg's scene detection via ffprobe:

```python
ffprobe -v quiet -show_entries frame=pts_time -of csv=p=0 \
  -f lavfi "movie={video_path},select=gt(scene\\,{threshold})"
```

This is essentially a `ThresholdDetector` -- it triggers when the difference between adjacent frames exceeds a fixed threshold. While fast, it produces false positives during fast camera movements and misses gradual transitions.

## Recommended Approach: PySceneDetect

### Why PySceneDetect

| Feature | ffmpeg select filter | PySceneDetect |
|---|---|---|
| Detection algorithms | 1 (threshold) | 5 (content, adaptive, threshold, hash, histogram) |
| Camera motion handling | Poor (many false positives) | Good (AdaptiveDetector) |
| Accuracy | Basic | High |
| Python API | None (subprocess) | Native Python |
| Scene metadata output | Timestamps only | Start/end pairs, frame numbers, images |
| Speed | Very fast | Moderate (but acceptable for pipeline use) |

### Detector Recommendations

**Primary: `AdaptiveDetector`** -- Best for long-form content (talks, podcasts, interviews):
- Two-pass algorithm: first calculates frame scores, then applies rolling average
- Handles fast camera motions without false positives
- Parameters: `adaptive_threshold=3.0`, `min_scene_len=15` (frames), `window_width=2`

**Secondary: `ContentDetector`** -- Good for general-purpose use:
- Single-pass, faster than AdaptiveDetector
- Converts frames to HSV and compares average channel differences
- Default threshold of 27.0 works well for most content
- Use when processing speed is more important than accuracy

### Integration Code

```python
from scenedetect import detect, AdaptiveDetector, ContentDetector

def detect_scenes_pyscenedetect(
    video_path: str,
    method: str = "adaptive",
    threshold: float | None = None,
    min_scene_len: int = 15,
) -> list[dict]:
    """
    Detect scene boundaries using PySceneDetect.

    Returns list of dicts with start_time, end_time, duration (all in seconds).
    """
    if method == "adaptive":
        detector = AdaptiveDetector(
            adaptive_threshold=threshold or 3.0,
            min_scene_len=min_scene_len,
        )
    else:
        detector = ContentDetector(
            threshold=threshold or 27.0,
            min_scene_len=min_scene_len,
        )

    scene_list = detect(str(video_path), detector)

    scenes = []
    for start, end in scene_list:
        scenes.append({
            "start_time": start.get_seconds(),
            "end_time": end.get_seconds(),
            "duration": end.get_seconds() - start.get_seconds(),
            "start_frame": start.get_frames(),
            "end_frame": end.get_frames(),
        })
    return scenes
```

### Installation

```bash
pip install scenedetect[opencv]
# or with uv:
uv add "scenedetect[opencv]"
```

Requires `ffmpeg` (already a system dependency for this project).

## LLM-Based Scene Selection

### Architecture

After scene detection, the workflow becomes:

1. **Detect scenes** -> list of scene boundaries with timestamps
2. **Generate thumbnails** for each scene (using ffmpeg to extract a representative frame)
3. **Enrich scene metadata**: duration, transcript segment (from existing Whisper output), thumbnail
4. **Send to LLM** with user's prompt describing desired content
5. **LLM returns** selected scene indices and reasoning
6. **Extract clips** from selected scenes using existing `extractor.py`

### LLM Prompt Design

The analyzer should receive:
- Scene list with timestamps, durations, and transcript excerpts
- User's description of what they want (e.g., "find the funniest moments" or "get all scenes about product features")
- Total video duration for context

Example structured prompt:

```
You are analyzing a video that has been split into {n} scenes.
The user wants: "{user_prompt}"

Here are the detected scenes:
Scene 1: [{start}-{end}] ({duration}s) Transcript: "{transcript_excerpt}"
Scene 2: [{start}-{end}] ({duration}s) Transcript: "{transcript_excerpt}"
...

Select the scenes that best match the user's request. For each selected scene,
provide the scene number and a brief explanation of why it was selected.
Return your response as JSON.
```

### Integration with Existing Pipeline

The scene detection step should be inserted between transcription and analysis:

```
download -> transcribe -> detect_scenes -> analyze(scenes + transcript) -> extract -> crop -> caption -> export
```

Scene data should be stored in the job record (JSON field) for UI display and re-selection.

## Codebase-Specific Implementation Notes

### Fitting into the Existing Architecture

The scene detection feature needs to integrate with the existing pipeline in `backend/app/services/pipeline.py`. Key integration points:

1. **New job mode**: Add `mode="scene"` alongside existing `"ai"` and `"manual"` modes in `JobRecord.mode` (currently String(10) in `db_models.py`).

2. **Pipeline insertion point**: In `pipeline.py:run_pipeline()`, after Step 2 (transcribe) at line ~188 and before Step 3 (analyze) at line ~190. The scene detection should run via `run_in_thread()` since it's CPU-bound (like Whisper).

3. **Scene data storage**: Add a `scene_data` column (Text, nullable) to `JobRecord` in `db_models.py`. Store as JSON array. Add corresponding `ALTER TABLE` in `main.py` startup migration.

4. **Analyzer modification**: The existing `analyzer.py` uses `beta.chat.completions.parse()` with the `AnalysisResponse` Pydantic model. For scene-based analysis, create a new function `analyze_scenes()` that:
   - Takes scenes list + transcript + user_prompt
   - Uses the same OpenAI structured output pattern
   - Returns `list[ClipSuggestion]` (reuses existing model)

5. **Thumbnail generation**: Add a helper in `scene_detector.py` to extract a thumbnail per scene:
   ```python
   def extract_scene_thumbnail(video_path: Path, timestamp: float, output_path: Path):
       subprocess.run([
           "ffmpeg", "-y", "-ss", str(timestamp),
           "-i", str(video_path),
           "-vframes", "1", "-q:v", "2",
           str(output_path),
       ], check=True, capture_output=True)
   ```

6. **API endpoint**: Add `GET /api/jobs/{job_id}/scenes` to return detected scenes with thumbnail URLs. This enables the frontend to display scenes for user selection.

### Scene-Aware Analyzer Prompt

Building on the existing `analyzer.py` pattern (which uses `_build_system_prompt` with `{min_duration}` and `{max_duration}` placeholders), the scene-aware system prompt should be:

```python
SCENE_SYSTEM_PROMPT = """You are an expert social media content strategist analyzing a video that has been split into {n_scenes} scenes.

The user wants to create short-form clips ({min_duration}-{max_duration} seconds) for social media.

You will receive:
1. A list of detected scenes with timestamps, durations, and transcript excerpts
2. Optional user instructions about what content to focus on

Rules:
1. Select scenes that would make engaging short-form clips
2. You may combine adjacent scenes if they form a cohesive narrative
3. Each selected clip MUST be {min_duration}-{max_duration} seconds long
4. Prefer scenes with: strong hooks, emotional peaks, humor, actionable advice, surprising facts
5. Return 3-5 clips, ranked by virality_score (10 = highest potential)
6. Provide reasoning for each selection
7. Clip start_time and end_time MUST align with scene boundaries"""
```

### Pydantic Model for Scene-Aware Analysis

```python
class SceneInfo(BaseModel):
    index: int
    start_time: float
    end_time: float
    duration: float
    transcript_excerpt: str

class SceneAnalysisRequest(BaseModel):
    scenes: list[SceneInfo]
    user_prompt: str | None = None
```

The response can reuse the existing `AnalysisResponse` model (which contains `list[ClipSuggestion]`).

## Competitive Context

- **Vizard.ai** uses proprietary scene detection + AI to suggest 6-10 clip moments from long videos
- **OpusClip** analyzes content for hooks, emotional peaks, and engagement potential with virality scoring
- **CapCut** offers basic smart cutting focused on the TikTok ecosystem

Implementing scene detection with LLM selection puts Regato on par with these competitors' core functionality.

## Sources

- [PySceneDetect GitHub](https://github.com/Breakthrough/PySceneDetect)
- [Comparing Scene Detection Algorithms](https://pyscenedetect.readthedocs.io/en/latest/scene-detection-&-splitting/comparing-scene-detection-algorithms.html)
- [PySceneDetect API Documentation](https://www.scenedetect.com/docs/latest/api.html)
- [Detection Algorithms API](https://www.scenedetect.com/docs/latest/api/detectors.html)
- [Best Scene Detection Tools for Video Editing (2025)](https://www.vidio.ai/blog/article/best-scene-detection-tools-for-video-editing)
- [OpusClip Blog: Scene & Cut Detection Tools](https://www.opus.pro/blog/best-scene-cut-detection-tools-for-editors)
