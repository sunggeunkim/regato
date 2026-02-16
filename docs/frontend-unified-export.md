# Frontend: Unified Clip Export

## Overview

This document describes the frontend changes for the unified clip export feature. Users can now choose a "Universal" export option that produces a single video file compatible with all three platforms (Instagram Reels, YouTube Shorts, and TikTok).

## Changes

### UploadForm (`frontend/src/components/UploadForm.jsx`)

- Added `useUniversalExport` state toggle
- Added `toggleUniversalExport()` handler that switches platforms to `["universal"]` when enabled or back to all individual platforms when disabled
- Updated `handleLoadTemplate()` to detect and restore the universal export state from saved templates
- Replaced flat platform checkbox list with a two-tier layout:
  - Top-level: Universal checkbox with description "(works on all platforms)"
  - Second-level: Individual platform checkboxes (hidden when Universal is selected)
- The `INDIVIDUAL_PLATFORMS` constant stores the default platform keys for toggling

### ClipCard (`frontend/src/components/ClipCard.jsx`)

- Added `"universal"` to `PLATFORM_LABELS` map
- Updated download/post button section to handle universal exports:
  - Universal exports show a green "Download" button (distinct from per-platform gray buttons)
  - Instead of a single "Post" button, universal exports show individual post buttons for all platforms (Instagram, YouTube, TikTok) since the same file works everywhere

### ClipList (`frontend/src/components/ClipList.jsx`)

- Added `isUniversalOnly` detection based on export platforms
- When all clips use universal export:
  - A green "Universal export" badge appears next to the clip count header
  - Per-platform filter buttons are hidden (since there's only one file per clip)
  - "Download All" button remains available

### ClipLibraryPage (`frontend/src/pages/ClipLibraryPage.jsx`)

- Added "Universal" option to the platform filter dropdown in the clip library search

### api.js

No changes needed. The existing `createJobFromURL()` and `createJobFromFile()` functions already pass the `platforms` string to the backend, so passing `"universal"` works automatically.

## Backend Support

### Exporter (`backend/app/services/exporter.py`)

Added `"universal"` preset to `PLATFORM_PRESETS` with specifications designed to be compatible across all platforms:
- Video bitrate: 8000k (matches YouTube, exceeds Instagram/TikTok requirements)
- Audio bitrate: 192k
- Audio sample rate: 48000 Hz
- Max duration: 60 seconds (minimum across platforms)
- FPS: 30

### Jobs Route (`backend/app/routes/jobs.py`)

Added `"universal"` to the `valid_platforms` set so jobs can be created with this platform.

## User Flow

1. User opens the upload form (dashboard or project page)
2. User checks the "Universal" checkbox under "Export for:"
3. The individual platform checkboxes are hidden
4. User submits a URL or uploads a video
5. Pipeline processes the video and exports with universal settings
6. On the job detail page, each clip shows:
   - A single green "Download" button
   - Three colored "Post" buttons (Instagram, YouTube, TikTok) that each copy the caption and open the respective upload page

## Tests

Tests in `backend/tests/test_unified_export.py`:
- `test_universal_preset_exists` - Verifies the preset exists
- `test_universal_preset_has_required_fields` - Verifies all encoding fields are present
- `test_universal_preset_compatible_with_all_platforms` - Verifies bitrate/fps/sample rate compatibility
- `test_create_job_with_universal_platform` - Integration test for job creation
- `test_create_job_rejects_invalid_platform` - Negative test for invalid platforms
- `test_create_job_universal_with_individual_rejected` - Tests mixed platform list
- `test_job_detail_shows_universal_platform` - Verifies API response format
- `test_job_detail_universal_clips_have_exports` - Full clip export round-trip test
