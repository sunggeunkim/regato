# Backend: Scene Detection (Feature #4)

## Overview

Scene detection enables users to automatically identify visual scene boundaries in videos, then use LLM-based analysis to select the best scenes for short-form clips. This adds a third job mode (`scene`) alongside `ai` and `manual`.

## Architecture

### Scene Detection Service (`app/services/scene_detector.py`)

Uses PySceneDetect library with two detection methods:

- **adaptive** (default): `AdaptiveDetector` with threshold 3.0. Best for most content, handles gradual changes.
- **content**: `ContentDetector` with threshold 27.0. Better for hard cuts.

Returns a list of scene dicts: `{index, start_time, end_time, duration}`.

Also provides `extract_scene_thumbnail()` to extract a JPEG frame at a given timestamp using ffmpeg.

### Scene Analysis (`app/services/analyzer.py`)

`analyze_scenes()` sends detected scene descriptions (with optional transcript excerpts) to OpenAI for selection. Uses `SCENE_SYSTEM_PROMPT` which instructs the LLM to select scenes suitable for short-form clips.

`_get_transcript_for_range()` extracts and truncates transcript text overlapping a time range (max 200 chars per scene).

### Pipeline Integration (`app/services/pipeline.py`)

When `mode="scene"`, the pipeline:
1. Downloads video and transcribes audio (same as ai mode)
2. Runs `detect_scenes()` on the video
3. Saves scene data to the job record
4. Calls `analyze_scenes()` with scenes + transcript + user prompt
5. Proceeds with extraction, cropping, captioning, export

### API Endpoints (`app/routes/jobs.py`)

- `POST /api/jobs` - Accepts `mode="scene"` with optional `user_prompt` and `system_prompt`
- `GET /api/jobs/{job_id}/scenes` - Returns stored scene data with thumbnail URLs
- `POST /api/jobs/{job_id}/detect-scenes` - Run scene detection on demand with configurable method, threshold, and min_scene_len

### Database Schema

- `jobs.scene_data` (TEXT) - JSON array of scene dicts
- `jobs.user_prompt` (TEXT) - User instructions for scene/ai mode
- `prompt_versions.user_prompt` (TEXT) - Stored in prompt version for scene/ai mode

## Dependencies

- `scenedetect[opencv]>=0.6.0` - PySceneDetect library
- `ffmpeg` - System binary for thumbnail extraction

## Tests

29 tests in `tests/test_scene_detection.py` covering:
- Scene detection service (7 tests): adaptive/content methods, custom threshold, empty video, file not found, invalid method, timestamp rounding
- Thumbnail extraction (2 tests): ffmpeg arguments, parent dir creation
- Transcript range extraction (4 tests): overlap, no overlap, truncation, short text
- Scene analysis (4 tests): basic, with transcript, with user_prompt, scene system prompt
- System prompt (2 tests): placeholders, building
- API integration (10 tests): scene mode creation, user_prompt storage, prompt version creation, invalid mode, scenes endpoint, scene data in response, manual mode exclusion, detect-scenes validation
