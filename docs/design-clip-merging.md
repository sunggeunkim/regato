# Design: Clip Merging Functionality

## Overview

Allow users to select multiple clips and merge them into a single combined clip. Supports clips from the same job or from different jobs/sources. The merged output can be exported to all platforms.

## Current State

- **ClipList** (`frontend/src/components/ClipList.jsx`): Already has multi-select functionality with checkboxes, "Select all" / "Deselect all", and "Download Selected" actions. This provides a foundation for selecting clips to merge.
- **ClipLibraryPage** (`frontend/src/pages/ClipLibraryPage.jsx`): Shows all clips across all jobs with filtering. Currently has no selection or bulk actions.
- **Backend**: No merge functionality exists. The `extractor.py` service handles single clip extraction via ffmpeg.

## Problem

1. **No way to combine clips** -- users who want to create compilations or longer videos from multiple short clips must use external tools.
2. **Cross-job clip selection** -- the Clip Library shows clips from all jobs but has no multi-select or bulk actions.
3. **Ordering control** -- when merging, users need to arrange clips in a specific sequence.

## Design Solution

### Approach: Two Entry Points

1. **From Job Detail page** -- merge selected clips within the same job (using existing checkbox selection in ClipList)
2. **From Clip Library page** -- merge clips across different jobs (new selection mode)

Both flows lead to the same **Merge Builder** panel.

### 1. Entry Point: Job Detail Page (ClipList)

The ClipList component already has multi-select. Add a "Merge selected" button next to "Download Selected":

```
[Select all]  Download Selected (3)  [Merge selected (3)]
```

**Specification:**
- Button appears when 2+ clips are selected
- Style: `bg-purple-600 hover:bg-purple-700 text-white text-sm px-3 py-1.5 rounded transition-colors`
- Purple color differentiates merge from download (blue)
- Clicking opens the Merge Builder panel below the selection controls

### 2. Entry Point: Clip Library Page

Add a selection mode toggle and merge action to the Clip Library:

```
+----------------------------------------------------------+
| Clip Library                                              |
| [Filter bar...]                                           |
|                                                           |
| [Select clips to merge]            3 clips found          |
+----------------------------------------------------------+
```

When "Select clips to merge" is clicked, enter selection mode:

```
+----------------------------------------------------------+
| Clip Library                              [Cancel merge]  |
| [Filter bar...]                                           |
|                                                           |
| Selected: 3 clips                [Merge selected (3)]    |
| [Clip with checkbox] [Clip with checkbox] ...             |
+----------------------------------------------------------+
```

**Specifications:**
- Toggle button: "Select clips to merge" in `text-sm text-purple-600 hover:text-purple-700`
- In selection mode, each ClipCard gets a checkbox (reuse existing `selectable` prop)
- Selection counter and "Merge selected" button appear in a sticky bar or inline
- "Cancel merge" resets selection and exits selection mode
- Minimum 2 clips required to merge

### 3. Merge Builder Panel

When merge is triggered (from either entry point), a full-width panel appears. On the Clip Library page it appears at the top; on Job Detail it appears below the clip list.

```
+------------------------------------------------------------------+
| Merge Clips                                             [Cancel]  |
|                                                                   |
|  Drag to reorder:                                                 |
|  +----------+  +----------+  +----------+                        |
|  | Clip 1   |  | Clip 2   |  | Clip 3   |  [+ Add more]         |
|  | thumb    |  | thumb    |  | thumb    |                        |
|  | 0:32     |  | 0:45     |  | 1:12     |                        |
|  | [x]      |  | [x]      |  | [x]      |                        |
|  +----------+  +----------+  +----------+                        |
|                                                                   |
|  Transition: (o) Cut  ( ) Crossfade  Fade duration: [0.5] sec    |
|                                                                   |
|  Total duration: 2:29                                             |
|                                                                   |
|  Title: [Merged clip - Feb 15, 2026_______________]              |
|                                                                   |
|  Export for: [x] Instagram  [x] YouTube  [x] TikTok              |
|                                                                   |
|  [Merge clips]                                                    |
+------------------------------------------------------------------+
```

#### Component: MergeBuilder

New component at `frontend/src/components/MergeBuilder.jsx`.

**Props:**
- `clips` -- array of selected clip objects (with id, title, preview_url, duration, job_id)
- `onMerge` -- callback when merge is submitted
- `onCancel` -- callback to close the panel

**State:**
- `orderedClips` -- the clips in user-specified order (drag-and-drop reorderable)
- `transition` -- "cut" | "crossfade" (default: "cut")
- `fadeDuration` -- crossfade duration in seconds (default: 0.5, range 0.1-2.0)
- `title` -- merged clip title (auto-generated default: "Merged clip - {date}")
- `platforms` -- export platforms (default: all three)
- `isMerging` -- loading state

#### Clip Thumbnails (Reorder List)

Each clip in the merge sequence is shown as a compact card:

```
+----------+
| [thumb]  |   <- video thumbnail (first frame or preview)
| Title    |   <- clip title, truncated
| 0:32     |   <- duration
| [x]      |   <- remove from merge
+----------+
```

**Specifications:**
- Card size: 120px wide, auto height
- Container: `bg-white border border-gray-200 rounded-lg p-2 cursor-grab`
- While dragging: `shadow-lg border-blue-300 opacity-75`
- Thumbnail: `w-full aspect-video object-cover rounded`
- Title: `text-xs text-gray-900 truncate mt-1`
- Duration: `text-xs text-gray-400`
- Remove button: `text-xs text-red-400 hover:text-red-600` with "x" text
- Horizontal scroll with flex-wrap if many clips

**Drag and drop:**
- Use HTML5 drag and drop API (native, no library needed for this simple case)
- Or use `onDragStart`/`onDragOver`/`onDrop` on each card
- Visual feedback: insertion indicator (blue line) between cards while dragging

#### "+ Add more" Button

At the end of the clip sequence, a dashed card to add more clips:

```
+----------+
|    +     |
| Add more |
+----------+
```

- Style: `border-2 border-dashed border-gray-300 rounded-lg flex items-center justify-center text-gray-400 hover:border-purple-400 hover:text-purple-500 cursor-pointer`
- Clicking opens a clip picker modal (see section 4)

#### Transition Controls

```
Transition: (o) Cut  ( ) Crossfade  Fade duration: [0.5] sec
```

- Radio buttons using the existing pill/toggle pattern: `text-sm px-3 py-1 rounded-full`
- Active: `bg-purple-600 text-white`
- Inactive: `bg-gray-200 text-gray-600 hover:bg-gray-300`
- Fade duration input appears only when "Crossfade" is selected
- Input: `w-16 text-sm bg-white border border-gray-300 rounded px-2 py-1`

#### Export Platform Checkboxes

Reuse the exact same pattern from UploadForm (lines 517-536):

```
Export for: [x] Instagram  [x] YouTube  [x] TikTok
```

#### Title Input

```
Title: [Merged clip - Feb 15, 2026_______________]
```

- Auto-generated default title
- Same input styling as other text inputs in the app

#### Merge Button

```
[Merge clips]
```

- Style: `bg-purple-600 hover:bg-purple-700 text-white font-medium px-6 py-3 rounded-lg transition-colors`
- Loading state: "Merging..." with disabled appearance
- After successful merge, navigate to the new job detail page

### 4. Clip Picker Modal

When "Add more" is clicked in the Merge Builder, a modal opens showing available clips with search/filter.

```
+----------------------------------------------------------+
| Add clips to merge                              [Close]   |
|                                                           |
| [Search clips...______] [Project dropdown] [All tags]     |
|                                                           |
| [ ] Clip Title 1 - Job Name - 0:32                       |
| [ ] Clip Title 2 - Job Name - 0:45                       |
| [x] Clip Title 3 - Job Name - 1:12  (already added)      |
| [ ] Clip Title 4 - Job Name - 0:28                       |
|                                                           |
|                   [Add selected (2)]                      |
+----------------------------------------------------------+
```

**Specifications:**
- Modal overlay: `fixed inset-0 bg-black/50 flex items-center justify-center z-50`
- Modal content: `bg-white rounded-lg shadow-xl max-w-2xl w-full max-h-[80vh] overflow-hidden`
- Search and filter controls at the top (reuse patterns from ClipLibraryPage)
- Clip list with checkboxes, scrollable
- Already-added clips are shown with disabled checkbox and "(already added)" label
- "Add selected" button at bottom: `bg-purple-600 hover:bg-purple-700 text-white text-sm px-4 py-2 rounded-lg`
- Uses the existing `searchClips` API function

### 5. Merge Processing

After clicking "Merge clips", the backend:

1. Creates a new JobRecord with `mode = "merge"`, `source_type = "merge"`
2. Downloads/locates all source clip files
3. Concatenates clips in order using ffmpeg concat protocol or filter_complex
4. Applies transitions if crossfade is selected
5. Crops to 9:16 (or maintains existing crop)
6. Adds captions (merged from each clip's word timestamps)
7. Exports for selected platforms
8. Emits SSE progress events (reusing existing pipeline progress system)

The user is navigated to the new job's detail page where they see the standard progress UI.

### 6. Backend API

**New endpoint: `POST /api/jobs/merge`**

```json
{
  "clip_ids": ["uuid-1", "uuid-2", "uuid-3"],
  "title": "Merged clip - Feb 15, 2026",
  "transition": "cut",
  "fade_duration": 0.5,
  "platforms": "instagram,youtube,tiktok",
  "project_id": "optional-project-id"
}
```

**Response:**
```json
{
  "job_id": "new-job-uuid",
  "status": "queued"
}
```

**New backend service: `merger.py`**

```python
def merge_clips(
    clip_paths: list[Path],
    output: Path,
    transition: str = "cut",
    fade_duration: float = 0.5,
) -> Path:
    """Merge multiple clips into one using ffmpeg."""
```

- For "cut" transition: use ffmpeg concat demuxer (fast, no re-encoding if formats match)
- For "crossfade": use ffmpeg `xfade` filter (requires re-encoding)

**ffmpeg concat demuxer approach (same-format clips, lossless, fastest):**
```python
# Create concat list file
with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False) as f:
    for path in clip_paths:
        f.write(f"file '{path}'\n")
    concat_file = f.name

subprocess.run([
    "ffmpeg", "-y",
    "-f", "concat", "-safe", "0",
    "-i", concat_file,
    "-c", "copy",
    "-movflags", "+faststart",
    str(output_path),
], check=True, capture_output=True)
```

**ffmpeg concat filter approach (mixed formats, with re-encode):**
```python
# For clips from different sources with different specs
inputs = []
filter_parts = []
for i, path in enumerate(clip_paths):
    inputs.extend(["-i", str(path)])
    filter_parts.append(f"[{i}:v][{i}:a]")

filter_complex = "".join(filter_parts) + f"concat=n={len(clip_paths)}:v=1:a=1[outv][outa]"
```

### 7. Frontend API Addition

In `api.js`:

```javascript
export async function mergeClips(clipIds, title, transition, fadeDuration, platforms, projectId) {
  const res = await fetch(`${API_BASE}/jobs/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      clip_ids: clipIds,
      title,
      transition,
      fade_duration: fadeDuration,
      platforms,
      project_id: projectId || null,
    }),
  });
  return res.json();
}
```

## Component Specifications Summary

| Component | File | Type | Description |
|---|---|---|---|
| MergeBuilder | `frontend/src/components/MergeBuilder.jsx` | New | Main merge panel with reorder, transition, export controls |
| ClipPicker | `frontend/src/components/ClipPicker.jsx` | New | Modal for searching and adding clips to merge |
| ClipList | `frontend/src/components/ClipList.jsx` | Modified | Add "Merge selected" button when 2+ clips selected |
| ClipLibraryPage | `frontend/src/pages/ClipLibraryPage.jsx` | Modified | Add selection mode toggle and merge entry point |
| api.js | `frontend/src/api.js` | Modified | Add `mergeClips()` function |
| merger.py | `backend/app/services/merger.py` | New | ffmpeg concat/crossfade logic |
| jobs route | `backend/app/routes/jobs.py` | Modified | Add `POST /api/jobs/merge` endpoint |
| pipeline.py | `backend/app/services/pipeline.py` | Modified | Add merge pipeline variant |

## Visual Design Tokens

| Element | Tailwind Classes |
|---|---|
| Merge accent color | `purple-600` (distinguishes from standard blue actions) |
| Builder container | `bg-white border border-gray-200 rounded-lg p-6` |
| Clip card (in builder) | `bg-white border border-gray-200 rounded-lg p-2 cursor-grab` |
| Clip card (dragging) | `shadow-lg border-blue-300 opacity-75` |
| Add more card | `border-2 border-dashed border-gray-300 rounded-lg` |
| Modal overlay | `fixed inset-0 bg-black/50 z-50` |
| Modal content | `bg-white rounded-lg shadow-xl max-w-2xl w-full` |
| Merge button | `bg-purple-600 hover:bg-purple-700 text-white font-medium px-6 py-3 rounded-lg` |

## Accessibility

- Drag and drop has keyboard alternative: select a clip, then use arrow keys to move it in the sequence
- All clip cards in the reorder list have `role="listitem"` with the container as `role="list"`
- Screen reader announcements for reorder: "Clip moved to position 2 of 5"
- Modal traps focus and can be closed with Escape
- All interactive elements are keyboard accessible

## Edge Cases

- **Single clip selected** -- "Merge selected" button is disabled, shows tooltip "Select at least 2 clips"
- **Clips from different resolutions** -- ffmpeg re-encodes to a consistent output resolution (1080x1920 for 9:16). Backend handles this automatically.
- **Very many clips (10+)** -- horizontal scroll in the reorder area with overflow indication. No hard limit, but warn if total duration exceeds 5 minutes: "Merged clip will be {duration}. Short-form platforms recommend under 60 seconds."
- **Clip has been deleted** -- backend validates all clip_ids exist before starting merge. Returns 400 if any are missing.
- **Cross-job merge with different audio settings** -- merged output normalizes audio to consistent levels
- **Merge while a clip is being re-processed (from trim/edit)** -- prevent selecting clips that are in "processing" state
