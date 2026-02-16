# Clip Merging Frontend

## Overview

The clip merging frontend allows users to combine multiple clips into a single merged video. Users can reorder clips, choose transitions, select export platforms, and submit the merge for backend processing.

## Components

### MergeBuilder (`frontend/src/components/MergeBuilder.jsx`)

Main merge panel that displays selected clips and merge configuration.

**Props:**
- `initialClips` - Array of clip objects to start with
- `projectId` - Optional project ID for the merged output
- `onClose` - Callback to close the builder

**Features:**
- Editable title (auto-generated from first clip)
- Drag-to-reorder clip sequence with visual numbering
- Remove individual clips from the sequence
- "Add clips" button opens ClipPicker modal
- Transition selector: Cut (none), Fade, Dissolve with configurable duration
- Platform selection: Instagram, YouTube, TikTok, Universal (purple pill toggles)
- Merge button submits to `POST /api/clips/merge`
- After merge, navigates to the new job's detail page
- Validation: minimum 2 clips, at least one platform

**Styling:** Purple accent color for all merge-related elements, matching design spec.

### ClipPicker (`frontend/src/components/ClipPicker.jsx`)

Modal for searching and selecting clips to add to a merge.

**Props:**
- `onAdd(clips)` - Called with array of selected clip objects
- `onClose` - Close the modal
- `excludeIds` - Set of clip IDs already in the merge builder

**Features:**
- Search bar with 300ms debounce
- Fetches up to 50 clips from clip library API
- Checkbox selection with visual feedback
- Already-added clips shown as disabled with "Already added" label
- Video thumbnail previews
- Count display in footer and add button

## Modified Files

### ClipList (`frontend/src/components/ClipList.jsx`)

- Added "Merge Selected" button (purple) that appears when 2+ clips are selected
- Clicking opens MergeBuilder inline above the clip list
- Passes selected clips to MergeBuilder as `initialClips`
- Added `onClipUpdated` prop for clip editing integration

### ClipLibraryPage (`frontend/src/pages/ClipLibraryPage.jsx`)

- Added "Select clips to merge" toggle button in header
- When active, clips show selection checkboxes
- Purple info bar shows selection count with "Clear selection" button
- "Merge (N)" button appears when 2+ clips selected
- Opens MergeBuilder panel above the filter bar

### api.js (`frontend/src/api.js`)

New function:
- `mergeClips(options)` - POST /api/clips/merge with `{ clip_ids, title, transition, transition_duration, platforms, project_id }`

## API Contract

```
POST /api/clips/merge
Body: {
  "clip_ids": ["id1", "id2", "id3"],
  "title": "Merged clip title",
  "transition": "none" | "fade" | "dissolve",
  "transition_duration": 0.5,
  "platforms": ["instagram", "youtube", "tiktok"],
  "project_id": "optional"
}
Response: { "job_id": "new-job-id", "status": "processing" }
```

## Two Entry Points

1. **Job Detail Page** (via ClipList): Select clips from a single job, click "Merge Selected"
2. **Clip Library Page**: Toggle merge mode, select clips across any jobs, click "Merge"
