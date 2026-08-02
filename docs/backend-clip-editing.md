# Backend: Clip Editing (Feature 2)

## Overview

Clip editing adds enhanced video re-processing capabilities to existing clips. Users can trim clips with full pipeline re-processing, split clips into two parts, access source videos for editor preview, and extract individual frames.

## API Endpoints

### Enhanced Trim - `POST /api/clips/{clip_id}/trim`

Re-renders a clip from the source ranges the caller asks for, with full re-processing (re-extract, re-crop, re-caption, re-export).

The body takes one of two shapes.
A single range, as before:
```json
{
  "start_time": 15.0,
  "end_time": 35.0
}
```

Or an ordered list of ranges, which are stitched into one clip in the order given:
```json
{
  "segments": [
    {"start": 15.0, "end": 22.0},
    {"start": 40.0, "end": 48.0}
  ]
}
```

**Validation:**
- Exactly one shape: a body carrying both `segments` and `start_time`/`end_time` is rejected rather than given a precedence rule
- With the scalar shape, both `start_time` and `end_time` are required
- Every start and end must be a finite number, every start must be 0 or greater, and every end must be greater than its start
- `segments` must be a non-empty list of at most 50 `{start, end}` objects
- Segments must be ordered and must not overlap: the renderer stitches them in the order given, so an unordered or overlapping list would silently duplicate or drop footage
- Minimum clip duration is 1 second, applied to the sum across segments rather than to each one, so a clip built from several short beats is allowed
- Source video must exist on disk or in R2

**Response:**
```json
{
  "id": "clip-uuid",
  "start_time": 15.0,
  "end_time": 48.0,
  "duration": 15.0,
  "segments": [
    {"start": 15.0, "end": 22.0},
    {"start": 40.0, "end": 48.0}
  ],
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
Re-rendering runs through `services/clip_renderer.render_clip` (extract -> crop -> export per platform, uploading artifacts to object storage when configured; captions are skipped, since subtitles are a separate download), followed by an update of the clip's metadata and export records in the database.

Rendered files are written under the clip's own recorded artifact name (`ClipRecord.resolved_artifact_name`, e.g. `clip_001` for a standard clip or `story_001` for a story clip), not a name recomputed from the clip index - a story clip trims its real files rather than silently re-rendering nothing.

Trimming replaces the clip's segment list with the ranges the request asked for, so a multi-segment story clip can be edited as the multi-segment thing it is.
The clip is stored with `start_time`/`end_time` as the hull of those ranges and `duration` as their sum, per [ADR 0003](adr/0003-clip-records-its-artifact-name-and-segments.md); for a multi-segment clip the duration is therefore strictly less than `end_time - start_time`.

### Clip Transcript - `GET /api/clips/{clip_id}/transcript`

Returns the words spoken inside the clip, taken from the clip's own edited transcript when one exists and from the job transcript otherwise.
A word counts as inside the clip when it overlaps one of the clip's segments, so for a multi-segment clip the dialogue in the gaps - footage the viewer never hears - is left out.
Times are absolute source-video times, the timebase every persisted transcript uses.

### Subtitle Download - `GET /api/clips/{clip_id}/subtitle?format=srt|vtt`

Returns the same words as a subtitle file, with the times mapped onto the rendered clip's own timeline.
The rendered clip has the gaps removed, so each word is offset by the total duration of the segments that play before its own rather than by the clip's start time.
A word overhanging the edge of a segment is trimmed to that segment, since only the part inside it is played.
A clip's segments need not run in source-time order - manual grouping can put a later moment first - so both the transcript and the subtitles follow playback order rather than source time.
Caption burn-in (`POST /api/clips/{clip_id}/generate-captioned-edit`) uses the same gathering and rebasing, so burned-in captions and downloaded subtitles agree.

This behaviour is covered by `backend/tests/test_clip_segment_transcript.py`.

### Captioned Edit - `POST /api/clips/{clip_id}/generate-captioned-edit`

This section covers only the `burn_captions` flag and the fields it can leave empty.

The request body takes an optional `burn_captions` boolean, which defaults to `true`.
A non-boolean value is rejected with a 400.

The clean render is always produced, so every version has a `clean_filename` and a `clean_url`.
The captioned render is produced only when `burn_captions` is true, because burning captions is a full re-encode of the whole file.
When it is false, `captioned_filename` and `captioned_url` are both `null`, both in this response and wherever the version is read back.
Consumers must handle that null rather than building a URL out of a missing filename.

This behaviour is pinned by `backend/tests/test_burn_captions_flag.py`.

### Re-encoding a clip needs to know which file holds its video

Three endpoints re-encode an existing clip, and all three start from the same file - the clip's whole video, cropped, without captions:

- `POST /api/clips/{clip_id}/generate-captioned-edit`
- `POST /api/clips/{clip_id}/re-caption`
- `POST /api/clips/{clip_id}/edit-transcript`

Each render records the file it wrote, and these endpoints read that record rather than guessing a name.
When the clip does not record one and is not a single range, all three return **409** with a message telling the caller to re-render the clip.
That happens for a clip made of several ranges that was rendered before the file was recorded: there is genuinely no way to tell which file holds its video, and the plausible-looking candidate on disk is a leftover from a render of a different shape.
The request itself is fine, which is why it is a 409 and not a 400 - the clip's state is what is wrong, and re-rendering the clip fixes it for good.

See `docs/adr/0004-a-clip-records-the-video-it-was-rendered-to.md`.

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
- The clip's segments must run front to back in source time.
  A clip that deliberately opens on a later moment than it closes on cannot be split by source time, because the same instant sits before one segment and after another, so any partition would be arbitrary.
  Such a clip is rejected with a 400.
- Must be at least 0.5 seconds after the clip's earliest segment start
- Must be at least 0.5 seconds before the clip's latest segment end
- Must not land in a gap between segments, since that moment is not part of the clip
- Each half must keep at least 1 second of footage, measured as the sum of the ranges it keeps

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
- Gets rendered like the first half: extract, crop and export per platform, with captions skipped since subtitles are a separate download

Each half is rendered under the artifact name its own record carries, per [ADR 0003](adr/0003-clip-records-its-artifact-name-and-segments.md): the original half keeps the name it already had, and the new half records the name it is minted with.
So the original half's preview plays the freshly rendered video rather than the pre-split one, for a story clip as well as a standard one.

Each half keeps the ranges of the original clip that fall on its side of the split point, and the range containing the split point is cut in two.
A single-range clip therefore gives two single-range halves, and a multi-segment clip gives halves that can each carry several ranges.

In the response, `start_time` and `end_time` are the hull of a half: the earliest start and the latest end of its ranges.
`duration` is the sum of those ranges.
For a half with more than one range the two differ, because the hull spans gaps that the clip does not include.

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

The multi-segment trim shape is covered separately in `backend/tests/test_clip_trim_segments.py`.
