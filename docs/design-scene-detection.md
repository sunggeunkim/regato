# Design: Scene Detection and LLM-Based Scene Selection

## Overview

Allow users to detect scenes (shot boundaries) from a source video, visually browse them, select or describe which scenes they want, and have the LLM generate clips using only the selected scenes.

## Current State

- **Scene detector** (`backend/app/services/scene_detector.py`): Already exists. Uses ffprobe with scene detection filter to return a list of timestamps where scene changes occur. Returns only timestamps (no thumbnails or metadata).
- **Analyzer** (`backend/app/services/analyzer.py`): Takes a transcript and system prompt, returns clip suggestions. Does not currently accept scene information.
- **UploadForm** (`frontend/src/components/UploadForm.jsx`): Has "AI Selection" and "Manual Clips" modes. No scene-based mode exists.

## Problem

1. **No visual scene browsing** -- users cannot see what scenes exist in their video before clip generation.
2. **No scene-based clip generation** -- the LLM only works from transcript text, not from visual scene information.
3. **No scene filtering** -- users cannot include/exclude specific scenes from clip generation.

## Design Solution

### Approach: Scene-Aware Mode

Add a third mode ("Scene-based") to the UploadForm alongside "AI Selection" and "Manual Clips". This mode runs scene detection first, shows results, lets the user select scenes and provide natural language guidance, then generates clips.

### User Flow

1. User selects "Scene-based" mode in UploadForm
2. User provides a video URL or file upload
3. User clicks "Detect scenes" (instead of "Create Clips")
4. Backend runs scene detection, returns scene timestamps and thumbnails
5. User sees a visual scene browser with thumbnails
6. User selects/deselects scenes and optionally provides text instructions
7. User clicks "Generate clips from selected scenes"
8. Backend runs the standard pipeline but with scene constraints passed to the LLM
9. Clips are generated only from the selected scenes

### Workflow Variant: Post-Job Scene Detection

For videos that have already been processed (job is complete), users can also trigger scene detection from the Job Detail page to refine or regenerate clips.

### 1. Mode Toggle (UploadForm Enhancement)

Add "Scene-based" as a third mode option:

```
Mode: [AI Selection] [Manual Clips] [Scene-based]
```

**Specification:**
- New button in the existing mode toggle row (UploadForm.jsx lines 319-343)
- Style: same pill button pattern as existing modes
- Active: `bg-green-600 text-white`
- Inactive: `bg-gray-200 text-gray-600 hover:bg-gray-300`
- Green color distinguishes from AI (blue) and Manual (blue, but now purple for differentiation)

### 2. Scene-Based Mode Panel (in UploadForm)

When "Scene-based" mode is selected, show scene-specific controls instead of AI/Manual controls:

```
+----------------------------------------------------------+
| [YouTube URL input]  [Detect scenes]                      |
| Title: [optional]                                        |
|                                                          |
| Scene detection sensitivity: [====o=====] 0.4            |
|                                                          |
| (After detection)                                        |
| Detected 12 scenes:                                      |
| +------+ +------+ +------+ +------+ +------+ +------+   |
| |[x]   | |[x]   | |[ ]   | |[x]   | |[ ]   | |[x]   |  |
| | thumb| | thumb| | thumb| | thumb| | thumb| | thumb|   |
| | 0:00 | | 0:15 | | 0:32 | | 0:48 | | 1:05 | | 1:22 |  |
| | 15s  | | 17s  | | 16s  | | 17s  | | 17s  | | 14s  |  |
| +------+ +------+ +------+ +------+ +------+ +------+   |
| (scrollable grid)                                        |
|                                                          |
| [Select all]  [Deselect all]  8 of 12 selected           |
|                                                          |
| Instructions for LLM (optional):                         |
| [Focus on scenes with people talking, skip B-roll___]     |
|                                                          |
| Clip duration: [15] to [60] seconds                      |
| Export for: [x] Instagram [x] YouTube [x] TikTok         |
|                                                          |
| [Generate clips from 8 scenes]                           |
+----------------------------------------------------------+
```

### 3. Scene Card Component

New component at `frontend/src/components/SceneCard.jsx`.

```
+--------+
| [x]    |  <- checkbox in top-left corner
|        |
| [thumb]|  <- scene thumbnail (first frame of scene)
|        |
| 0:15   |  <- scene start time
| 17s    |  <- scene duration
+--------+
```

**Specifications:**
- Card size: 140px wide, auto height
- Container: `bg-white border rounded-lg overflow-hidden cursor-pointer transition-all`
- Selected: `border-green-500 border-2 ring-2 ring-green-200`
- Unselected: `border-gray-200 hover:border-gray-300`
- Checkbox: positioned absolute top-left, `m-1.5`, `rounded border-gray-300 text-green-600 focus:ring-green-500`
- Thumbnail: `w-full aspect-video object-cover` (16:9 or source ratio)
- Time label: `text-xs text-gray-500 font-mono px-2 py-1`
- Duration label: `text-xs text-gray-400 px-2 pb-1`
- Clicking the card toggles selection (same as clicking checkbox)

### 4. Scene Grid

Container for SceneCard components:

```
grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-2
```

- If more than 12 scenes, wrap in a scrollable container: `max-h-80 overflow-y-auto`
- Selection controls below: "Select all" / "Deselect all" links + count

**Selection controls:**
```
[Select all]  [Deselect all]  8 of 12 selected
```
- Links: `text-sm text-green-600 hover:text-green-700`
- Count: `text-sm text-gray-500`

### 5. Scene Detection Sensitivity

```
Scene detection sensitivity: [====o=====] 0.4
```

**Specifications:**
- Range input (slider): min 0.1, max 0.9, step 0.1, default 0.4
- Style: native range input with `w-32` width
- Value display: `text-sm text-gray-500 font-mono`
- Help text below: `text-xs text-gray-400` -- "Lower values detect more scenes (more sensitive). Default: 0.4"
- Changing sensitivity after detection shows a "Re-detect" button

### 6. Scene Thumbnails (Backend)

The scene detector currently returns only timestamps. For the UI to show thumbnails, the backend needs to generate them.

**New backend functionality:**
- After scene detection, extract a thumbnail for each scene using ffmpeg:
  ```
  ffmpeg -ss {timestamp} -i {video} -frames:v 1 -q:v 5 scene_{i}.jpg
  ```
- Store thumbnails in `data/jobs/{job_id}/scenes/`
- Return scene data as:
  ```json
  {
    "scenes": [
      {
        "index": 0,
        "start_time": 0.0,
        "end_time": 15.3,
        "duration": 15.3,
        "thumbnail_url": "/api/jobs/{job_id}/scenes/0/thumbnail"
      }
    ]
  }
  ```

**New endpoint: `POST /api/jobs/{job_id}/detect-scenes`**
- Body: `{ "threshold": 0.4 }`
- Triggers scene detection, generates thumbnails
- Returns scene list

**New endpoint: `GET /api/jobs/{job_id}/scenes`**
- Returns cached scene list if already detected

**New endpoint: `GET /api/jobs/{job_id}/scenes/{index}/thumbnail`**
- Serves the scene thumbnail image

### 7. LLM Integration with Scenes

When the user clicks "Generate clips from selected scenes", the system:

1. Filters the transcript to only include segments within selected scenes
2. Passes scene information to the LLM alongside the transcript
3. The LLM generates clips constrained to the selected scenes

**Enhanced analyzer prompt (appended to system prompt):**

```
The user has selected specific scenes from the video. Only generate clips
from within these scene boundaries:
{scene_list_with_timestamps}

User's additional instructions: {custom_instructions}
```

**Backend flow:**
1. Filter transcript segments to only include text within selected scene time ranges
2. Build scene context string listing selected scenes with timestamps
3. Pass to analyzer as additional context (similar to custom_instructions design)

### 8. Post-Job Scene Detection (Job Detail Page)

For completed jobs, add a "Detect scenes" action in the JobDetailPage:

```
View transcript | Detect scenes
```

**Location:** In the bottom section of JobDetailPage (lines 276-291), alongside the transcript toggle.

**Flow:**
1. User clicks "Detect scenes"
2. Scene browser panel appears (same SceneGrid component)
3. User can select scenes and click "Regenerate clips from selected scenes"
4. Creates a new job using the same source but with scene constraints

**Specification:**
- Toggle link: `text-sm text-green-600 hover:text-green-700`
- Panel appears below, styled as: `mt-4 bg-white border border-gray-200 rounded-lg p-4`

### 9. Two-Step Flow in UploadForm

The scene-based mode changes the submit flow from one step (Create Clips) to two steps:

**Step 1: Detect scenes**
- Button text: "Detect scenes" instead of "Create Clips"
- Style: `bg-green-600 hover:bg-green-700 text-white font-medium px-6 py-3 rounded-lg`
- Loading state: "Detecting scenes..."
- Result: Scene browser appears, button changes to Step 2

**Step 2: Generate clips**
- Button text: "Generate clips from {n} scenes"
- Style: same green button
- Loading state: "Creating clips..."
- Result: navigates to job detail page

### 10. Scene-Based Mode State

New state variables in UploadForm:

```javascript
// Scene-based mode state
const [scenes, setScenes] = useState([]);
const [selectedScenes, setSelectedScenes] = useState(new Set());
const [sceneThreshold, setSceneThreshold] = useState(0.4);
const [scenesDetected, setScenesDetected] = useState(false);
const [detectingScenes, setDetectingScenes] = useState(false);
const [sceneInstructions, setSceneInstructions] = useState("");
```

## Component Specifications Summary

| Component | File | Type | Description |
|---|---|---|---|
| SceneCard | `frontend/src/components/SceneCard.jsx` | New | Individual scene thumbnail with selection checkbox |
| SceneGrid | `frontend/src/components/SceneGrid.jsx` | New | Grid layout of SceneCards with select all/deselect all |
| UploadForm | `frontend/src/components/UploadForm.jsx` | Modified | Add "Scene-based" mode, detection controls, two-step flow |
| JobDetailPage | `frontend/src/pages/JobDetailPage.jsx` | Modified | Add "Detect scenes" toggle and scene browser |
| api.js | `frontend/src/api.js` | Modified | Add detectScenes, getScenes, createJobFromScenes |
| scene_detector.py | `backend/app/services/scene_detector.py` | Modified | Add thumbnail generation, return structured scene data |
| analyzer.py | `backend/app/services/analyzer.py` | Modified | Accept scene constraints, filter transcript |
| jobs route | `backend/app/routes/jobs.py` | Modified | Add scene detection and scene-based job endpoints |

## Visual Design Tokens

| Element | Tailwind Classes |
|---|---|
| Scene accent color | `green-600` (distinguishes from AI blue and merge purple) |
| Scene card (selected) | `border-green-500 border-2 ring-2 ring-green-200` |
| Scene card (unselected) | `border-gray-200 hover:border-gray-300` |
| Mode button (active) | `bg-green-600 text-white` |
| Detect/Generate button | `bg-green-600 hover:bg-green-700 text-white font-medium` |
| Scene grid | `grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6 gap-2` |
| Scrollable container | `max-h-80 overflow-y-auto` |

## API Additions

```javascript
// api.js
export async function detectScenes(jobId, threshold = 0.4) { ... }
export async function getScenes(jobId) { ... }
export async function createJobWithScenes(url_or_file, projectId, selectedSceneIndices, instructions, options) { ... }
```

## Accessibility

- SceneCards are keyboard navigable (tab between cards, space/enter to toggle)
- Checkbox label includes scene number and time: "Scene 3, starting at 0:32"
- Grid uses `role="grid"` with `role="gridcell"` on each card
- "Select all" / "Deselect all" announces count change via aria-live
- Sensitivity slider has `aria-label="Scene detection sensitivity"`

## Edge Cases

- **No scenes detected** -- show message: "No scene changes detected. Try lowering the sensitivity threshold." with a link to re-detect.
- **Video too short (< 5 seconds)** -- disable scene-based mode, show tooltip: "Video is too short for scene detection."
- **Very many scenes (50+)** -- show first 30 with "Show all {n} scenes" expand button. Scrollable container prevents page overflow.
- **Detection takes too long** -- show progress indicator "Analyzing video frames... this may take a minute for long videos"
- **All scenes deselected** -- "Generate clips" button disabled with message "Select at least one scene"
- **Scene detection on already-processed job** -- when regenerating, create a new job rather than modifying the existing one
- **Thumbnail generation failure** -- fall back to a solid gray placeholder with the scene number
