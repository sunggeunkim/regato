# Backend: Clip Merging (Feature 3)

## Overview

Clip merging allows users to combine multiple clips into a single merged video with optional transitions and multi-platform export. Clips can come from the same job or different jobs, enabling cross-job compilations.

## API Endpoint

### POST /api/clips/merge

Merge multiple clips into a single video.

**Authentication:** Required (approved user)

**Request Body:**
```json
{
  "clip_ids": ["clip-uuid-1", "clip-uuid-2", "clip-uuid-3"],
  "title": "Merged clip",
  "transition": "none",
  "transition_duration": 0.5,
  "platforms": ["instagram", "youtube", "tiktok"],
  "project_id": "optional-project-uuid"
}
```

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `clip_ids` | string[] | Yes | - | At least 2 clip IDs to merge, in order |
| `title` | string | No | "Merged clip" | Title for the merged output |
| `transition` | string | No | "none" | Transition type: `none`, `fade`, or `dissolve` |
| `transition_duration` | float | No | 0.5 | Duration of transition in seconds (0.1-2.0), only used with `fade`/`dissolve` |
| `platforms` | string[] or string | No | "instagram,youtube,tiktok" | Target export platforms |
| `project_id` | string | No | null | Associate merged job with a project |

**Response (200):**
```json
{
  "job_id": "new-job-uuid",
  "status": "queued"
}
```

**Error Responses:**
- `400` - Invalid input (fewer than 2 clips, invalid transition, clip not found, invalid project, etc.)
- `401` - Not authenticated
- `403` - User not approved

## Transition Mapping

The API uses user-friendly transition names that map to the internal merger service:

| API Transition | Merger Service | Description |
|---|---|---|
| `none` | `cut` | Direct concatenation, no transition effect |
| `fade` | `crossfade` | Crossfade transition between clips |
| `dissolve` | `crossfade` | Same as fade (alias) |

## Merge Pipeline

When a merge is requested, a background async task runs the following pipeline:

1. **Collect clips** - Downloads/locates clip files for each clip ID.
   Prefers the captioned version, then the uncaptioned whole-clip video the clip records (`ClipRecord.edit_base_filename`), then the raw extracted clip.
   A clip that records no uncaptioned video falls straight through to the raw clip.
   Nothing is picked up by name convention: for a clip made of several ranges, a file sitting under that name is a leftover from a render of a different shape, and merging it in would put the wrong footage in the merged video with no error anywhere.
   See `docs/adr/0004-a-clip-records-the-video-it-was-rendered-to.md`.
2. **Merge** - Uses `merger.merge_clips()` to combine clips via ffmpeg.
3. **Export** - Runs `exporter.export_for_platform()` for each target platform.
4. **Create records** - Creates a `ClipRecord` and `ClipExportRecord` entries for the merged output.
5. **Update job** - Sets job status to `complete` with 100% progress.

Progress is emitted via SSE events on `/api/jobs/{job_id}/events`.

## Merger Service

Located at `backend/app/services/merger.py`.

### merge_clips(clip_paths, output, transition, fade_duration)

Main entry point. Accepts a list of clip file paths and produces a merged output.

- **cut transition**: Uses ffmpeg concat filter (`[0:v][0:a][1:v][1:a]...concat=n=N:v=1:a=1`) for consistent re-encoded output.
- **crossfade transition**: Uses ffmpeg `xfade` and `acrossfade` filters. For 2 clips, a single xfade pass. For 3+ clips, chains xfades incrementally through temp files.

### Internal Functions

- `_merge_concat(clip_paths, output)` - Concat filter merge
- `_merge_crossfade(clip_paths, output, fade_duration)` - Xfade merge with chaining for 3+ clips
- `_get_duration(video_path)` - ffprobe duration extraction

## Job Record

Merge jobs are created with:
- `mode = "merge"`
- `source_type = "merge"`
- `status` progresses: `queued` -> `processing` -> `complete` (or `failed`)

## File Structure

Merged output files are stored under `data/jobs/{merge_job_id}/clips/`:
- `merged.mp4` - The raw merged video
- `merged_instagram.mp4` - Platform-specific export
- `merged_youtube.mp4`
- `merged_tiktok.mp4`

## Cross-Job Merging

Clips from different jobs can be merged as long as the authenticated user has access to all source jobs. The source clip files are located by job ID and the clip's own recorded artifact name (`ClipRecord.resolved_artifact_name`, e.g. `clip_001` or `story_001`), and downloaded from R2 if not available locally.

## Tests

Test file: `backend/tests/test_clip_merging.py` (24 tests)

Test categories:
- **Basic merge** - 2 clips, 3 clips, 5 clips, cross-job
- **Transitions** - none, fade, dissolve, default duration
- **Validation** - minimum clips, empty IDs, invalid transition, invalid platforms
- **Auth** - unauthenticated, pending user
- **Access control** - other user's clips, mixed ownership
- **Edge cases** - duplicate clip IDs, nonexistent project, missing platforms defaults
