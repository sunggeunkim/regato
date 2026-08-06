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
- Playback stops at the end of a range, and a note under the video says which one
- Split cuts the clip where the playhead is, sent as a position on the rendered clip
- Word-level transcript editing, with a version name recorded for each saved edit

**Playback stops at the end of a range:**

The player holds the whole source video, so left alone it runs straight through the clip's end and on into footage the clip does not contain.
Somebody setting the end point cannot then tell whether the last word finishes inside the clip or just after it, which is the one thing they are listening for.
So playback pauses on reaching the end of any of the clip's ranges, and snaps to that moment exactly, leaving the clip's real last frame on screen.
Pressing play again carries on past it, because what comes next is often what decides where the end belongs.
A note under the video says which range it stopped at.
It is worked out from where the playhead is and the ranges as they stand (`stoppedSegment`), not from the fact that playback once stopped, so seeking away from the boundary or dragging it elsewhere takes the note with it.
Both of those are ordinary editing, and a note still claiming the video is stopped somewhere it is not is simply wrong.

An end the playhead is already sitting on is played straight through, or the video would stop again the instant it was played and there would be no way past the end at all - snapping to an end lands on a whole frame, which can be a fraction short of it.
That is asked of the position each time playback starts or the playhead lands somewhere new (`endParkedAt`), not remembered from the last stop.
The difference matters: an end that was remembered stays skipped after the ranges have been edited into something else, so a boundary dragged away and back would never be stopped at again.
Asking the position instead needs no record of who moved the playhead or why, and covers resuming from a stop, the editor's own snap and the user dragging the scrubber with one rule.

The check runs once per animation frame, not only on the video's `timeupdate` event, which fires about four times a second.
A quarter of a second of audio from outside the clip is a syllable, and it is the syllable being judged.
Both drive the same check, because neither is enough on its own: a hidden tab gets no animation frames but goes on playing, audibly, so frames alone would let a backgrounded clip run past its end and a backgrounded preview run through the gaps.
`timeupdate` fires either way and covers that, at its own coarser precision.

Only an interval that playback could actually have covered counts as reaching an end.
A wider one means the playhead jumped, and treating that as reaching an end would haul it back to a boundary the user deliberately left - which is what clicking a word further along the video would otherwise do.
A seek needs catching separately, though, because a short one is narrow enough to look like playing: assigning `currentTime` moves the playhead at once while `seeked` arrives a task later, so the check also stands down whenever the player's `seeking` flag is up, which the seek sets synchronously.

Preview shares that loop: for it an end is a cut to the next range rather than a stop, except the last, which stops like any other end.
How far through the arrangement it has got is not tracked either - `nextPreviewStart` reads that off the end just reached.
A count would have to be kept in step with a list the user can reorder, add to and delete from while the preview is playing, and reordering mid-preview would leave it pointing at whatever now sits at that position.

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
- `endCrossed` - the end of a range playback ran past between two moments, so the editor knows when to stop; null for an interval too wide to have been played
- `endParkedAt` - the end the playhead is sitting on, which is the one to play through rather than stop at again
- `nextPreviewStart` - where a preview goes on reaching an end, or null when it should stop there; read off the end reached rather than counted along
- `stoppedSegment` - which range the "stopped at the end" note is about, or -1 once it no longer describes anything true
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
