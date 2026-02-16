# Backend: Clip Editing (Feature 2)

## Overview

Clip editing adds enhanced video re-processing capabilities to existing clips. Users can trim clips with full pipeline re-processing, split clips into two parts, access source videos for editor preview, and extract individual frames.

## API Endpoints

### Enhanced Trim - `POST /api/clips/{clip_id}/trim`

Trims a clip to new start/end times with full re-processing (re-extract, re-crop, re-caption, re-export).

**Request body:**
```json
{
  "start_time": 15.0,
  "end_time": 35.0
}
```

**Validation:**
- Both `start_time` and `end_time` are required
- `end_time` must be greater than `start_time`
- Minimum clip duration is 1 second
- Source video must exist on disk or in R2

**Response:**
```json
{
  "id": "clip-uuid",
  "start_time": 15.0,
  "end_time": 35.0,
  "duration": 20.0,
  "status": "trimmed",
  "exports": [
    {
      "platform": "instagram",
      "filename": "clip_001_instagram.mp4",
      "file_size_bytes": 1234567,
      "download_url": "/api/clips/job-id/clip_001_instagram.mp4"
    }
  ]
}
```

**Processing pipeline:**
1. Extract clip segment from source video (`extractor.extract_clip`)
2. Crop to vertical 9:16 with face detection (`cropper.crop_to_vertical`)
3. Burn captions from transcript words in time range (`captioner.burn_captions`)
4. Export for each platform (`exporter.export_for_platform`)
5. Upload artifacts to R2 (when configured)
6. Update clip metadata and export records in database

### Split - `POST /api/clips/{clip_id}/split`

Splits a clip into two separate clips at the given timestamp. The original clip is updated to the first half, and a new clip record is created for the second half.

**Request body:**
```json
{
  "split_time": 25.0
}
```

**Validation:**
- `split_time` is required
- Must be at least 0.5 seconds after clip start time
- Must be at least 0.5 seconds before clip end time

**Response:**
```json
{
  "status": "split",
  "clips": [
    {
      "id": "original-clip-id",
      "index": 0,
      "start_time": 10.0,
      "end_time": 25.0,
      "duration": 15.0,
      "exports": [...]
    },
    {
      "id": "new-clip-id",
      "index": 2,
      "start_time": 25.0,
      "end_time": 40.0,
      "duration": 15.0,
      "exports": [...]
    }
  ]
}
```

The new clip:
- Gets index = max(existing indices) + 1
- Inherits title with " (part 2)" suffix, description, virality_score, reasoning
- Gets full pipeline processing (extract, crop, caption, export)

### Source Video - `GET /api/jobs/{job_id}/source-video`

Serves the original source video for editor preview.

- Returns R2 presigned URL redirect (307) when available
- Falls back to local file serving
- Returns 404 if source video not found

### Frame Extraction - `GET /api/jobs/{job_id}/frame?t={seconds}`

Extracts a single JPEG frame at the given timestamp from the source video.

**Query parameters:**
- `t` (float): Timestamp in seconds (must be non-negative, defaults to 0)

**Response:** JPEG image file

Extracted frames are cached in `data/jobs/{job_id}/frames/`.

## Files Modified

- `backend/app/routes/clips.py` - Enhanced trim, added split, source-video, and frame endpoints
- `backend/tests/test_clip_editing.py` - 29 comprehensive tests

## Tests

```bash
cd backend
uv run pytest tests/test_clip_editing.py -v
```

29 tests covering:
- Metadata updates (3 tests)
- Enhanced trim with full re-processing (8 tests)
- Split with validation and new clip creation (8 tests)
- Source video serving with R2 fallback (5 tests)
- Frame extraction (5 tests)
