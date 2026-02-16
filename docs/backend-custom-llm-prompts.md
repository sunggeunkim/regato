# Backend: Custom LLM Prompt Support

## Overview

Users can now add custom instructions (user prompts) when generating clips. These instructions are appended to the transcript sent to the LLM, allowing users to guide clip selection without modifying the system prompt.

## Changes

### Database Models (`db_models.py`)

- **`PromptVersion.user_prompt`** (Text, nullable): Optional user instructions stored alongside the system prompt in prompt versions.
- **`JobRecord.user_prompt`** (Text, nullable): Per-job user instructions, preserved for reproducibility.
- **`PromptPreset`** (new table): Reusable prompt templates with `name`, `description`, `user_prompt`, and `is_global` flag.

### Schema Migrations (`main.py`)

Two new `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements for `jobs.user_prompt` and `prompt_versions.user_prompt`.

### Analyzer Service (`services/analyzer.py`)

- `analyze_transcript()` accepts a new `user_prompt` parameter.
- When provided, the user prompt is appended to the user message as: `"Additional instructions from the user:\n{user_prompt}"`.
- `MAX_USER_PROMPT_LENGTH = 2000` constant for validation reference.

### Pipeline (`services/pipeline.py`)

- Reads `user_prompt` from the job record.
- Falls back to the prompt version's `user_prompt` if no job-level user prompt is set.
- Passes `user_prompt` to `analyzer.analyze_transcript()`.

### Job Routes (`routes/jobs.py`)

- `POST /api/jobs` accepts `user_prompt` form field.
- Validates `user_prompt` length (max 2000 characters, returns 400 if exceeded).
- Stores `user_prompt` on the job record (only in AI mode; ignored in manual mode).
- When `system_prompt` is provided, creates a `PromptVersion` with both `system_prompt` and `user_prompt`.
- `GET /api/jobs/{job_id}` response includes `user_prompt`.

### Prompt Routes (`routes/prompts.py`)

- `POST /api/projects/{project_id}/prompts` accepts optional `user_prompt` (max 2000 chars).
- All prompt version responses include the `user_prompt` field.
- Default prompt (when no versions exist) returns `user_prompt: null`.

### Prompt Presets (new endpoints in `routes/prompts.py`)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/prompt-presets` | approved | List own + global presets |
| POST | `/api/prompt-presets` | approved | Create personal preset |
| POST | `/api/prompt-presets/global` | admin | Create global preset |
| GET | `/api/prompt-presets/{id}` | approved | Get preset (own or global) |
| PATCH | `/api/prompt-presets/{id}` | approved | Update own preset |
| DELETE | `/api/prompt-presets/{id}` | approved | Delete own preset |

**Preset fields:** `id`, `name`, `description`, `user_prompt`, `is_global`, `created_at`.

## Priority Logic

1. **Job-level `user_prompt`** takes highest priority.
2. **Prompt version's `user_prompt`** is used as fallback if job has no user_prompt.
3. If neither is set, no additional instructions are sent to the LLM.

## API Examples

### Create a job with custom instructions

```bash
curl -X POST /api/jobs \
  -F "youtube_url=https://youtube.com/watch?v=..." \
  -F "project_id=..." \
  -F "user_prompt=Focus on cooking tips and avoid any segments about sponsorships"
```

### Create a prompt preset

```bash
curl -X POST /api/prompt-presets \
  -H "Content-Type: application/json" \
  -d '{"name": "Funny Clips", "description": "Select humorous moments", "user_prompt": "Only select segments that are funny or contain jokes"}'
```

## Tests

- `tests/test_prompts.py` - 24 tests covering prompt versions with user_prompt, and full CRUD for presets.
- `tests/test_custom_prompts.py` - 10 tests covering analyzer integration, job creation with user_prompt, validation, and mode handling.
