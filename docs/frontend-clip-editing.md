# Clip Editing Frontend

## Overview

The clip editing frontend provides inline trim and split functionality for generated clips. A clip is one or more ranges of the source video, and the editor works on the whole set: users can visually adjust each range using a timeline with draggable handles, add and reorder ranges, preview the result, and apply changes that trigger backend re-processing.

## Components

### UnifiedClipEditor (`frontend/src/components/UnifiedClipEditor.jsx`)

Main editing panel that expands below a ClipCard when "Edit clip" is clicked.
It replaced an earlier `ClipEditor.jsx`, which nothing rendered by the end and which carried its own copy of the source-time split arithmetic.

**Props:**
- `clip` - Clip object with id, start_time, end_time, duration, segments, preview_url, job_id
- `onSave` - Callback after a trim, split or version is applied (refreshes clip list)
- `onClose` - Callback to collapse the editor

**Features:**
- A clip is a list of source ranges, and the panel edits the whole list: add a range at the playhead, select one to trim, reorder them, remove one
- Video player loaded with the source video, opening on the clip's first moment
- ThumbnailStrip and the trim Timeline, both scoped to the range currently selected
- Numeric time inputs (M:SS.s format) for precise adjustment
- Preview plays the clip rather than the source, stepping range to range in the arranged order
- Split cuts the clip where the playhead is, sent as a position on the rendered clip
- Word-level transcript editing, with a version name recorded for each saved edit

**Two timelines, and the difference between them:**

Everything except ClipTimeline addresses *source time*, a position in the original video, because building a clip means reaching anywhere in it.
The rendered clip has its own *clip time*, which runs 0 to the total footage kept with the gaps taken out.
Confusing the two is the recurring bug in this area, so the arithmetic that maps between them lives in one place - see clipSegments below - rather than inline in the component.

### SegmentPanel (`frontend/src/components/SegmentPanel.jsx`)

The whole clip at a glance: a strip spanning the entire source video with the clip's pieces marked on it, and a row per piece to trim, reorder or remove.

The strip spans the whole video rather than a window around the clip, because a piece can be added from anywhere, and where the pieces sit relative to each other is the thing a window cannot show.

A clip with one piece gets the strip and an add button but no list: no single row with its reorder buttons greyed out, and no total that would only repeat the duration already shown below.
That is the surface nearly every clip uses, so it stays as it was.

### ClipTimeline (`frontend/src/components/ClipTimeline.jsx`)

The clip as the viewer will see it: the pieces laid end to end with the gaps taken out, running 0 to the total kept.

Only rendered for a clip of several pieces; for one it would be a relabelled copy of the trim timeline below it.
Clicking it seeks the source player to the moment that plays at that point, so there is one playhead and the two views cannot drift.

This exists because splitting is a question about the rendered clip, and on the source timeline most of a story clip is footage the clip does not contain, so there was nowhere valid to ask from.

### clipSegments (`frontend/src/clipSegments.js`)

Pure functions, and the only home for the segment arithmetic:

- `segmentsOf(clip)` - a clip's ranges, falling back to its hull for a clip saved before ranges existed
- `totalDuration` / `hull` - what the viewer watches, versus the span across the source video
- `sourceToClipTime` / `clipToSourceTime` - between the two timelines; the first returns null for a moment in a gap
- `addSegmentAt` / `removeSegment` / `moveSegment` / `updateSegment` - editing the list
- `validationError` - why a set cannot be saved, mirroring what the backend enforces
- `splitRefusalReason` - why the clip cannot be split where the playhead is
- `spliceEditedWords` - the job transcript with the clip's edited words back in their places
- `wordsInSegments` / `wordsInWindow` - the words the clip says, and the words a given view can draw

Covered by `clipSegments.test.js`, the project's first frontend tests, run by `npm test` (Vitest) and in CI.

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
- UnifiedClipEditor panel renders below card when toggled
- New `onClipUpdated` prop passed through from ClipList
- `showEditor` state controls editor visibility

### ClipList (`frontend/src/components/ClipList.jsx`)

- Accepts `onClipUpdated` prop and passes it to each ClipCard

### JobDetailPage (`frontend/src/pages/JobDetailPage.jsx`)

- Passes `fetchJob` as `onClipUpdated` to ClipList for refresh after edits

### api.js (`frontend/src/api.js`)

New functions:
- `splitClip(clipId, clipOffset)` - POST /api/clips/{clipId}/split, where the offset is a position on the rendered clip
- `trimClip(clipId, segments)` - POST /api/clips/{clipId}/trim with the whole list of ranges
- `getSourceVideoUrl(jobId)` - Returns URL for /api/jobs/{jobId}/source-video
- `getThumbnailStripUrl(jobId, start, end, count)` - Returns URL for thumbnail strip

## Backend Endpoints Used

- `POST /api/clips/{clipId}/trim` - Re-render from an edited list of ranges (re-processing pipeline)
- `POST /api/clips/{clipId}/split` - Cut a clip in two at a position on the rendered clip
- `GET /api/jobs/{jobId}/source-video` - Serve source video for editor
- `GET /api/jobs/{jobId}/thumbnail-strip` - Serve frame thumbnails
