# Scene Detection UI

## Overview

The scene detection UI allows users to detect scene boundaries in uploaded videos, view detected scenes as a thumbnail grid, and use scene-based clip generation as a third job mode alongside AI and Manual modes.

## Features

### Scene Detection Mode in Upload Form

A new "Scene Detection" mode button appears alongside "AI Selection" and "Manual Clips" in the UploadForm component. When selected:

- A teal-themed description panel explains the mode
- Duration controls (min/max clip length) are available
- Custom instructions (user_prompt) can guide AI scene selection
- Prompt presets can be loaded and saved

### Scene Viewer Component

The `SceneViewer` component (`frontend/src/components/SceneViewer.jsx`) provides:

- **Detection controls**: Choose between "adaptive" and "content" detection methods
- **Detect/Re-detect button**: Triggers scene detection on the backend
- **Thumbnail grid**: Displays detected scenes with thumbnails in a responsive grid (2-4 columns)
- **Scene selection**: Click scenes to select/deselect them, with visual checkmark indicators
- **Select all/clear**: Bulk selection controls with count display
- **Time display**: Shows start time, end time, and duration for each scene

### Job Detail Page Integration

The JobDetailPage now includes:

- **Scene mode badge**: Teal-colored "Scene" badge for scene-mode jobs
- **View scenes button**: Expandable section showing the SceneViewer for completed jobs
- **Scene count**: Shows number of detected scenes if scene_data exists on the job

### Universal Export

A "Universal" export option generates a single video file compatible with all platforms (Instagram, YouTube, TikTok):

- Checkbox toggle in UploadForm switches between universal and per-platform selection
- ClipCard shows green download button with post buttons for all three platforms
- ClipList shows "Universal export" badge when all clips use universal format
- ClipLibraryPage includes "Universal" in the platform filter dropdown

### Custom LLM Prompts (user_prompt)

Both AI and Scene modes support custom instructions:

- Textarea for free-form instructions (up to 2000 characters)
- Prompt presets: save, load, and delete reusable instruction sets
- Instructions are sent as `user_prompt` in the job creation API

## API Functions

New functions in `frontend/src/api.js`:

- `getScenes(jobId)` - GET /api/jobs/{jobId}/scenes
- `detectScenes(jobId, options)` - POST /api/jobs/{jobId}/detect-scenes

Options for `detectScenes`:
- `method`: "adaptive" (default) or "content"
- `threshold`: Detection sensitivity (optional)
- `min_scene_len`: Minimum scene length in frames (optional, default 15)

## Files Modified

- `frontend/src/api.js` - Added `getScenes` and `detectScenes` functions
- `frontend/src/components/SceneViewer.jsx` - New component
- `frontend/src/components/UploadForm.jsx` - Added scene mode, universal export, custom prompts
- `frontend/src/pages/JobDetailPage.jsx` - Added SceneViewer, scene mode badge, custom instructions
- `frontend/src/components/ClipCard.jsx` - Universal platform support
- `frontend/src/components/ClipList.jsx` - Universal export badge
- `frontend/src/pages/ClipLibraryPage.jsx` - Universal platform filter
- `backend/tests/test_scene_detection.py` - Fixed and expanded scene detection tests
