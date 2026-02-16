# Frontend: Custom LLM Prompts and Prompt Presets

## Overview

Frontend support for the custom LLM prompt feature (Task #5). Users can provide additional instructions when creating jobs to guide AI clip selection, and save/reuse those instructions as presets.

## Changes

### api.js (`frontend/src/api.js`)

- Added `user_prompt` field to `createJobFromURL()` and `createJobFromFile()` form data
- Added prompt preset API functions:
  - `listPromptPresets()` - GET /api/prompt-presets
  - `createPromptPreset(name, description, userPrompt)` - POST /api/prompt-presets
  - `updatePromptPreset(presetId, data)` - PATCH /api/prompt-presets/:id
  - `deletePromptPreset(presetId)` - DELETE /api/prompt-presets/:id

### UploadForm (`frontend/src/components/UploadForm.jsx`)

- Added `userPrompt` state (text field, max 2000 chars)
- Added `promptPresets` state loaded on mount via `listPromptPresets()`
- Added `showPresets` toggle and `savingPreset` loading state
- Loads `user_prompt` from latest prompt version on project change
- Loads `user_prompt` when switching prompt versions
- Sends `user_prompt` in `buildOptions()` when AI mode is active
- UI additions in AI mode section:
  - "Custom instructions" textarea with character counter
  - Preset selector (clickable chips that fill the textarea)
  - "Save as preset" button to save current instructions as a reusable preset

### JobDetailPage (`frontend/src/pages/JobDetailPage.jsx`)

- Shows "Custom instructions" indicator in job metadata header (indigo text)
- Expandable indigo-colored panel below tags showing the full user_prompt text

## User Flow

1. In the upload form (AI mode), user types custom instructions like "Focus on funny moments"
2. Optionally, user clicks "Save as preset" to save for reuse
3. On subsequent jobs, user can click "Use preset" to see available presets and apply one
4. The job detail page shows the custom instructions used for that job
