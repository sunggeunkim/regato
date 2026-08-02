# Design: Clip Cutting and Editing Capabilities

> **Superseded. Kept as the record of what was proposed, not of what exists.**
>
> This was written before the feature was built, and the feature has moved since.
> Split now takes a position on the rendered clip rather than a source timestamp, trim takes a list of ranges rather than one start and one end, and a clip is no longer one contiguous stretch of video at all.
> The "Current State" section below describes the codebase as it was in February 2026.
>
> For how any of this behaves today, read [`backend-clip-editing.md`](backend-clip-editing.md), which documents the endpoints as built, and the ADRs in [`adr/`](adr/) for the decisions behind them.
>
> Nothing here should be treated as a contract. Where the two disagree, the other document is right.

## Overview

Allow users to trim, cut, and adjust clips after they have been generated. Currently, users can only edit clip title/description text and re-caption. This feature adds visual timeline-based trimming, split functionality, and a preview-before-apply workflow.

## Current State

- **ClipCard** (`frontend/src/components/ClipCard.jsx`): Displays clip with video preview, title/description editing (inline), re-caption button, social caption generator, download/post buttons.
- **VideoPreview** (`frontend/src/components/VideoPreview.jsx`): Simple `<video>` element with native controls inside a 9:16 aspect ratio container.
- **Backend trim endpoint** (`/api/clips/{clip_id}/trim`): Already exists at `backend/app/routes/clips.py:154`. Accepts `start_time` and `end_time`, updates the clip record in the database. However, it only updates metadata -- it does not re-extract/re-crop/re-caption/re-export the video files.
- **Backend extractor** (`backend/app/services/extractor.py`): `extract_clip()` function that cuts video using ffmpeg with frame-accurate re-encoding.

## Problem

1. **No visual trim controls** -- users cannot visually select start/end points on a timeline.
2. **Trim is metadata-only** -- the existing trim endpoint updates timestamps but does not regenerate the video files, making it functionally broken.
3. **No preview before committing** -- users cannot see the result of a trim before it is applied.
4. **No split functionality** -- users cannot split a clip into two separate clips.

## Design Solution

### 1. Clip Editor Panel (Inline Expansion)

When a user clicks "Edit clip" on a ClipCard, an editor panel expands below the clip card. This keeps the user in context rather than navigating to a separate page.

#### Layout

```
+------------------------------------------------------------------+
| ClipCard (existing)                                              |
|  [Video Preview] | Title, description, score, timing, downloads  |
|                  | [Edit clip] [Re-caption] [Generate caption]   |
+------------------------------------------------------------------+
| Clip Editor (expanded)                                     [Close]|
|                                                                   |
|  +-------------------------------------------------------------+ |
|  |  [=====Video Player (wider, 16:9 or source ratio)===========]| |
|  |                          >> / ||                              | |
|  +-------------------------------------------------------------+ |
|                                                                   |
|  Thumbnail strip:                                                 |
|  [frame][frame][frame][frame][frame][frame][frame][frame][frame]  |
|                                                                   |
|  Timeline:                                                        |
|  0:00 [|||XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX|||] 2:35           |
|       ^ start handle                    end handle ^              |
|                        v playhead                                 |
|                                                                   |
|  Start: [0:12.3]  End: [1:45.8]  Duration: 1:33.5                |
|                                                                   |
|  [Preview]  [Split at playhead]  [Reset]  [Apply trim]           |
+------------------------------------------------------------------+
```

#### Component: ClipEditor

New component at `frontend/src/components/ClipEditor.jsx`.

**Props:**
- `clip` -- the clip object (id, start_time, end_time, duration, preview_url, job_id)
- `onSave` -- callback when trim is applied and video is regenerated
- `onClose` -- callback to collapse the editor

**State:**
- `trimStart` / `trimEnd` -- the adjusted start/end times (relative to original source video)
- `isDragging` -- which handle is being dragged ("start" | "end" | null)
- `isPreviewPlaying` -- whether the preview-within-trim is active
- `isApplying` -- loading state while the backend regenerates files

**Behavior:**
- The video player uses the source video (not the exported clip), loaded from `/api/jobs/{job_id}/source-video` or a new endpoint that serves the source video. If the source is not available, fall back to the clip's preview URL.
- Trim handles on the timeline constrain the playback region.
- The "Preview" button plays only the selected trim range.
- "Apply trim" calls the backend, which re-extracts, re-crops, re-captions, and re-exports.
- "Split at playhead" creates a new clip record from the playhead position to the current end, and trims the current clip to end at the playhead.

### 2. Thumbnail Strip Component

New component at `frontend/src/components/ThumbnailStrip.jsx`.

Displays a row of evenly-spaced frame thumbnails beneath the video player, providing visual context for the timeline. This helps users identify specific moments without scrubbing.

```
[frame][frame][frame][frame][frame][frame][frame][frame][frame][frame]
```

**Props:**
- `jobId` -- the job ID (to fetch thumbnails from backend)
- `startTime` / `endTime` -- the clip's time range in the source video
- `count` -- number of thumbnails (default: 10-20 depending on clip duration)

**Specifications:**
- Container: `flex w-full h-12 rounded overflow-hidden`
- Each thumbnail: `flex-1 object-cover h-full` (stretched to fill, no gaps)
- Thumbnails outside the trim range have `opacity-40` overlay
- Loading state: gray placeholder rectangles with subtle pulse animation

**Backend endpoints:**
- `GET /api/jobs/{job_id}/thumbnail-strip?start={s}&end={e}&count={n}` -- returns an array of JPEG thumbnail URLs at evenly-spaced intervals within the time range
- `GET /api/jobs/{job_id}/frame?t={timestamp}` -- returns a single JPEG frame at the given timestamp (for scrubbing/seeking preview)

**Thumbnail generation (backend):**
```bash
ffmpeg -ss {timestamp} -i {source_video} -frames:v 1 -q:v 8 -vf scale=160:-1 thumb_{i}.jpg
```

Thumbnails are cached in `data/jobs/{job_id}/thumbnails/` after first generation.

### 3. Timeline Component

New component at `frontend/src/components/Timeline.jsx`.

```
+------------------------------------------------------------+
|  0:00 [|||XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX|||] 2:35     |
|       <-> start                               end <->       |
|                    ^ playhead                               |
+------------------------------------------------------------+
```

**Specifications:**
- Container: full width, height 48px, `bg-gray-100 rounded-lg` with inner `bg-blue-500/20` for the selected region
- Start/End handles: 12px wide, full height, `bg-blue-600 rounded cursor-col-resize` with hover state `bg-blue-700`
- Playhead: thin vertical line (2px), `bg-red-500`, positioned based on current video time
- Time labels: `text-xs text-gray-500 font-mono` at left (0:00) and right (total duration)
- The trimmed-out regions (before start handle, after end handle) are shown with `bg-gray-300/50` overlay to visually indicate they will be removed

**Interaction:**
- Drag start handle left/right to adjust trim start
- Drag end handle left/right to adjust trim end
- Click anywhere on the timeline to seek the video to that position
- Handles snap to 0.1-second increments
- Minimum trim duration: 1 second (handles cannot be closer than 1 second apart)
- Mouse cursor changes to `col-resize` when hovering handles

**Implementation:**
- Uses mouse events (mousedown, mousemove, mouseup) on the timeline div
- Position calculations: `(mouseX - timelineLeft) / timelineWidth * totalDuration`
- Playhead position synced to video element's `timeupdate` event

### 4. Numeric Time Inputs

Below the timeline, precise time inputs for start/end:

```
Start: [0:12.3]  End: [1:45.8]  Duration: 1:33.5
```

**Specifications:**
- Format: `M:SS.s` (minutes:seconds.tenths)
- Input type: text with pattern validation
- Style: `w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1 text-gray-900 focus:outline-none focus:border-blue-500`
- Duration is read-only, calculated display in `text-sm text-gray-500`
- Changes to numeric inputs update the timeline handles and vice versa

### 5. Action Buttons

```
[Preview]  [Split at playhead]  [Reset]  [Apply trim]
```

| Button | Style | Behavior |
|---|---|---|
| Preview | `text-sm text-blue-600 hover:text-blue-700` | Plays video from trimStart to trimEnd, then pauses |
| Split at playhead | `text-sm text-purple-600 hover:text-purple-700` | Creates new clip at playhead position (see Split section) |
| Reset | `text-sm text-gray-500 hover:text-gray-700` | Resets trimStart/trimEnd to original clip values |
| Apply trim | `bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium px-4 py-2 rounded-lg` | Submits trim to backend, shows loading state |

### 6. Split Functionality

"Split at playhead" divides one clip into two clips at the current playhead position.

**User flow:**
1. User positions the playhead at the desired split point (by clicking timeline or pausing video)
2. User clicks "Split at playhead"
3. Confirmation dialog: "Split clip into two parts at {time}?"
4. Backend creates a new clip record and adjusts the current clip
5. Both clips appear in the clip list
6. The editor closes and the clip list refreshes

**Backend:**
- New endpoint: `POST /api/clips/{clip_id}/split`
- Body: `{ "split_time": 45.3 }` (in seconds, relative to source video)
- Creates a new ClipRecord with:
  - `start_time = split_time`
  - `end_time = original_clip.end_time`
  - `index = max_index_in_job + 1`
  - `title = original_clip.title + " (part 2)"`
- Updates original clip: `end_time = split_time`
- Both clips need re-extraction, re-cropping, re-captioning, re-exporting (async task)
- Returns both clip IDs and a processing status

**ffmpeg split approach:**
```bash
# First half (re-encode for frame accuracy)
ffmpeg -y -i input.mp4 -ss {start} -to {split_point} \
  -c:v libx264 -preset fast -crf 18 -c:a aac -b:a 192k first_half.mp4
# Second half
ffmpeg -y -i input.mp4 -ss {split_point} -to {end} \
  -c:v libx264 -preset fast -crf 18 -c:a aac -b:a 192k second_half.mp4
```

### 7. Apply Trim (Full Re-processing)

The current trim endpoint only updates metadata. The "Apply trim" action needs to trigger a full re-processing pipeline for the clip:

1. Re-extract from source video with new timestamps
2. Re-crop to 9:16
3. Re-caption with existing transcript words in new range
4. Re-export for all target platforms

**Backend:**
- Enhanced endpoint: `POST /api/clips/{clip_id}/trim`
- Body: `{ "start_time": 12.3, "end_time": 105.8 }`
- Instead of just updating the DB, trigger an async re-processing task
- Returns immediately with `{ "status": "processing" }`
- The clip list should poll or use SSE to detect when re-processing completes

**ffmpeg trim approach:**
```bash
# Frame-accurate extraction (re-encodes for precision)
ffmpeg -y -i input.mp4 \
  -ss {start_time} -to {end_time} \
  -c:v libx264 -preset fast -crf 18 \
  -c:a aac -b:a 192k \
  -movflags +faststart \
  output.mp4
```

Note: Using `-ss` after `-i` (output seeking) is frame-accurate but slower. For user-facing trimming where precision matters, use output seeking.

**Frontend loading state:**
- While processing, the ClipCard shows a subtle loading indicator (pulsing border or overlay)
- The "Apply trim" button changes to "Processing..." and is disabled
- When complete, the clip refreshes with new video files

### 8. Integration with ClipCard

Add "Edit clip" button to ClipCard's action row (line 149-175 in ClipCard.jsx):

```jsx
<button
  onClick={() => setShowEditor(!showEditor)}
  className="text-xs text-blue-600 hover:text-blue-700"
>
  {showEditor ? "Close editor" : "Edit clip"}
</button>
```

When `showEditor` is true, render `<ClipEditor>` below the ClipCard content.

### 9. Source Video Access

The editor needs access to the original source video (not the cropped/captioned clip) for accurate timeline editing.

**New backend endpoint:**
- `GET /api/jobs/{job_id}/source-video` -- serves the downloaded source video file
- Uses the same pattern as clip download (R2 presigned URL fallback to local file)
- This endpoint already partially exists through the file serving pattern

The video player in the editor loads the source video and constrains playback to the clip's time range.

## Component Specifications Summary

| Component | File | Type | Description |
|---|---|---|---|
| ClipEditor | `frontend/src/components/ClipEditor.jsx` | New | Main editing panel with video player, thumbnail strip, timeline, controls |
| ThumbnailStrip | `frontend/src/components/ThumbnailStrip.jsx` | New | Row of evenly-spaced frame thumbnails for visual context |
| Timeline | `frontend/src/components/Timeline.jsx` | New | Draggable trim handles, playhead, click-to-seek |
| ClipCard | `frontend/src/components/ClipCard.jsx` | Modified | Add "Edit clip" toggle, render ClipEditor when expanded |
| clips route | `backend/app/routes/clips.py` | Modified | Enhance trim endpoint to trigger re-processing; add split, thumbnail-strip, and frame endpoints |
| pipeline.py | `backend/app/services/pipeline.py` | Modified | Add `reprocess_clip()` function for trim/split |
| api.js | `frontend/src/api.js` | Modified | Add `splitClip(clipId, splitTime)`, `getThumbnailStrip(jobId, start, end, count)` functions |

## Visual Design Tokens (Consistent with Existing App)

| Element | Tailwind Classes |
|---|---|
| Editor container | `bg-white border border-gray-200 rounded-lg p-4 mt-2` |
| Timeline track | `bg-gray-200 rounded-full h-10 relative` |
| Selected region | `bg-blue-100 h-full absolute rounded` |
| Trim handles | `w-3 h-full bg-blue-600 rounded cursor-col-resize hover:bg-blue-700 absolute` |
| Playhead | `w-0.5 h-full bg-red-500 absolute pointer-events-none` |
| Trimmed-out region | `bg-gray-300/50 h-full absolute` |
| Time inputs | `w-24 text-sm font-mono bg-white border border-gray-300 rounded px-2 py-1` |
| Primary action | `bg-blue-600 hover:bg-blue-700 text-white text-sm font-medium px-4 py-2 rounded-lg` |
| Secondary action | `text-sm text-blue-600 hover:text-blue-700` |
| Destructive action | `text-sm text-red-500 hover:text-red-600` |

## Accessibility

- Timeline handles are keyboard-accessible (focusable, arrow keys move in 0.1s increments)
- ARIA labels on handles: "Trim start handle" and "Trim end handle"
- ARIA role="slider" on timeline handles with aria-valuemin, aria-valuemax, aria-valuenow
- Time inputs accept keyboard entry directly
- All buttons have descriptive text (no icon-only buttons)
- Focus is managed: when editor opens, focus moves to the editor panel

## Edge Cases

- **Source video unavailable** -- show a warning message and disable the editor. "Source video not available. Clip editing requires the original video file."
- **Clip shorter than 1 second after trim** -- prevent (minimum 1 second), show validation message
- **Split at the very start or end** -- prevent (split point must be > 0.5s from either edge)
- **Concurrent editing** -- if two users edit the same clip, last-write-wins (no locking in v1)
- **Re-processing failure** -- show error state on the clip card, allow retry
- **Large source videos** -- video player streams via HTTP range requests (native browser behavior), no special handling needed
- **Mobile/touch** -- timeline handles should also work with touch events (touchstart, touchmove, touchend). Handle size increased to 16px on mobile for better touch targets.

## Future Enhancements (Not in Scope for v1)

- Audio waveform visualization overlaid on the thumbnail strip
- Text-based editing (edit transcript text to edit video, as seen in Vizard)
- Multi-clip timeline (editing multiple clips from the same source simultaneously)
- Undo/redo for trim operations
- Keyboard shortcuts (J/K/L for playback speed, I/O for in/out points)
- Frame-by-frame stepping with arrow keys
- Zoomable timeline ruler with numeric scale and subdivision dots (not just tick marks) for a professional, tool-like feel and better zoom level perception
