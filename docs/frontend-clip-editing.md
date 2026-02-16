# Clip Editing Frontend

## Overview

The clip editing frontend provides inline trim and split functionality for generated clips. Users can visually adjust clip boundaries using a timeline with draggable handles, preview changes, and apply trims that trigger backend re-processing.

## Components

### ClipEditor (`frontend/src/components/ClipEditor.jsx`)

Main editing panel that expands below a ClipCard when "Edit clip" is clicked.

**Props:**
- `clip` - Clip object with id, start_time, end_time, duration, preview_url, job_id
- `onSave` - Callback after trim/split is applied (refreshes clip list)
- `onClose` - Callback to collapse the editor

**Features:**
- Video player loaded with source video, constrained to clip time range
- ThumbnailStrip for visual context
- Interactive Timeline with draggable trim handles
- Numeric time inputs (M:SS.s format) for precise adjustment
- Preview button plays only the selected trim range
- Split at playhead creates two clips from current position
- Apply trim sends new boundaries to backend
- Source video availability check with graceful fallback

### Timeline (`frontend/src/components/Timeline.jsx`)

Interactive timeline bar with draggable start/end trim handles and a playhead.

**Props:**
- `duration` - Total clip duration in seconds
- `trimStart` / `trimEnd` - Current trim boundaries
- `currentTime` - Playhead position
- `onTrimStartChange(t)` / `onTrimEndChange(t)` - Handle drag callbacks
- `onSeek(t)` - Click-to-seek callback

**Interactions:**
- Drag start/end handles to adjust trim boundaries
- Click on timeline to seek video
- Keyboard: Arrow keys move handles in 0.1s increments
- Handles snap to 0.1s increments
- Minimum 1s between handles
- Touch event support for mobile

**Accessibility:**
- ARIA role="slider" on handles
- Keyboard navigation (ArrowLeft/ArrowRight)
- aria-label, aria-valuemin, aria-valuemax, aria-valuenow

### ThumbnailStrip (`frontend/src/components/ThumbnailStrip.jsx`)

Row of evenly-spaced frame thumbnails for visual context.

**Props:**
- `jobId` - Job ID for fetching thumbnails
- `startTime` / `endTime` - Clip time range in source video
- `trimStart` / `trimEnd` - Current trim boundaries
- `count` - Number of thumbnails (default 10)

**Behavior:**
- Fetches thumbnails from `/api/jobs/{jobId}/thumbnail-strip`
- Thumbnails outside trim range shown with dark overlay
- Loading state: gray placeholder rectangles with pulse animation
- Silently hidden if thumbnail endpoint is unavailable

## Modified Files

### ClipCard (`frontend/src/components/ClipCard.jsx`)

- Added "Edit clip" button in the action row
- ClipEditor panel renders below card when toggled
- New `onClipUpdated` prop passed through from ClipList
- `showEditor` state controls editor visibility

### ClipList (`frontend/src/components/ClipList.jsx`)

- Accepts `onClipUpdated` prop and passes it to each ClipCard

### JobDetailPage (`frontend/src/pages/JobDetailPage.jsx`)

- Passes `fetchJob` as `onClipUpdated` to ClipList for refresh after edits

### api.js (`frontend/src/api.js`)

New functions:
- `splitClip(clipId, splitTime)` - POST /api/clips/{clipId}/split
- `getSourceVideoUrl(jobId)` - Returns URL for /api/jobs/{jobId}/source-video
- `getThumbnailStripUrl(jobId, start, end, count)` - Returns URL for thumbnail strip

## Backend Endpoints Used

- `POST /api/clips/{clipId}/trim` - Apply trim (re-processing pipeline)
- `POST /api/clips/{clipId}/split` - Split clip at timestamp
- `GET /api/jobs/{jobId}/source-video` - Serve source video for editor
- `GET /api/jobs/{jobId}/thumbnail-strip` - Serve frame thumbnails
