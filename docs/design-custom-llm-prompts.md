# Design: Custom LLM Prompt Support for Clip Generation

## Overview

Allow users to provide additional custom instructions to the LLM when generating clips, giving them more control over what types of segments are selected, the style of titles/descriptions, and other generation behavior.

## Current State

The existing UI already has a **system prompt editor** inside the UploadForm component (`frontend/src/components/UploadForm.jsx`, lines 460-513). This is accessible when:
- Mode is set to "AI Selection"
- User clicks "Edit AI prompt"
- Only available within a project context (prompt versions are project-scoped)

The current prompt editor replaces the entire system prompt. This is powerful but intimidating for most users. The existing `analyzer.py` takes a single `system_prompt` parameter and passes it to OpenAI.

## Problem

1. **The system prompt editor is all-or-nothing** -- users must understand and edit the full system prompt to customize behavior. Most users just want to add simple instructions like "focus on funny moments" or "avoid segments with background noise."
2. **No prompt presets/examples** -- users start from a blank slate (or the default prompt) with no guidance.
3. **Custom prompts are not preserved** -- when a job is created, the system prompt used is saved via the prompt version system, but there is no dedicated field for the user's custom instructions separate from the system prompt.
4. **No non-project prompt customization** -- the Quick Create flow on the dashboard has no prompt customization at all.

## Design Solution

### Approach: User Prompt Field (Additive)

Instead of requiring users to edit the entire system prompt, add a separate **"Custom Instructions"** text field that gets appended to the system prompt as additional user-level guidance. The existing system prompt editor remains available for advanced users.

### User Flow

1. User navigates to a project page or uses the upload form
2. In AI mode, below the duration controls, a new "Custom instructions" textarea is visible (collapsed by default on project pages, always visible on non-project uploads)
3. User types natural-language instructions: e.g., "Focus on the cooking tips, skip any sponsor mentions"
4. Optionally, user selects from preset instruction chips
5. User submits the job -- custom instructions are sent alongside the system prompt
6. Custom instructions are stored with the job record for reproducibility
7. On the job detail page, the custom instructions used are displayed in the job metadata

### UI Components

#### 1. Custom Instructions Input (in UploadForm)

Location: Below the duration controls, above the prompt editor toggle, in AI mode only.

```
+----------------------------------------------------------+
| Custom instructions (optional)                           |
| +------------------------------------------------------+ |
| | e.g., "Focus on funny moments, keep titles short"    | |
| |                                                      | |
| +------------------------------------------------------+ |
|                                                          |
| Presets: [Funny clips] [Key insights] [Controversial]   |
|          [How-to steps] [Emotional moments]              |
+----------------------------------------------------------+
```

**Specifications:**
- Label: "Custom instructions" with "(optional)" in gray
- Textarea: 2 rows default, resizable vertically, monospace font not needed (plain text)
- Placeholder text: `e.g., "Focus on funny moments, keep titles short"`
- Character limit: 500 characters (shown as counter when > 400 chars typed)
- Preset chips: pill-shaped buttons below the textarea. Clicking one appends the text to the textarea (does not replace). Uses the existing pill/chip style: `text-sm px-3 py-1 rounded-full` with `bg-gray-200 text-gray-600 hover:bg-gray-300`
- Collapsible: On project pages (where the system prompt editor exists), show as a toggle link "Add custom instructions" that expands the section. On non-project flows, show inline.

**Preset suggestions (initial set):**
| Chip Label | Appended Text |
|---|---|
| Funny clips | Focus on humorous and entertaining moments. |
| Key insights | Prioritize segments with key takeaways and actionable advice. |
| Controversial | Look for bold claims, hot takes, or debate-worthy statements. |
| How-to steps | Select step-by-step instructional segments. |
| Emotional moments | Find emotionally compelling or heartfelt segments. |
| Short & punchy | Prefer clips closer to the minimum duration with strong hooks. |

**Visual style (consistent with existing app):**
- Same input styling as other textareas in the form: `w-full bg-white border border-gray-300 rounded-lg px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:border-blue-500 disabled:opacity-50 resize-y`
- Preset chips follow the existing toggle button pattern from CaptionStyleEditor's ToggleGroup
- Section wrapped in a `border border-gray-200 rounded-lg p-3` container (like other collapsible sections)

#### 2. Job Detail Display

On the JobDetailPage, when a job was created with custom instructions, display them in the metadata area below the existing prompt version info.

```
AI | Prompt v3 (15-60s)
Custom: "Focus on funny moments, keep titles short"
```

**Specifications:**
- Shown as a new line in the metadata row (line 156-198 of JobDetailPage.jsx)
- Text format: `Custom: "{instructions}"` in `text-xs text-gray-400` (matching existing metadata style)
- Truncated with ellipsis if longer than 80 characters, with full text shown on hover via `title` attribute

#### 3. Quick Create Enhancement (Dashboard)

Add a minimal custom instructions option to the Quick Create form on the dashboard.

```
+----------------------------------------------------------+
| [YouTube URL input] [Project dropdown] [Go]              |
| + Add instructions                                       |
+----------------------------------------------------------+
```

When "Add instructions" is clicked:
```
+----------------------------------------------------------+
| [YouTube URL input] [Project dropdown] [Go]              |
| [Custom instructions textarea, 1 row]            [Hide]  |
+----------------------------------------------------------+
```

**Specifications:**
- Toggle link: "Add instructions" / "Hide instructions" in `text-sm text-blue-600 hover:text-blue-700` (matching existing toggle link style)
- Textarea: single row, same styling as the URL input
- No preset chips in Quick Create (keep it minimal)

### Data Flow

#### Frontend to Backend

The `custom_instructions` field is added to the form data sent when creating a job:

```
FormData:
  youtube_url: "..."
  custom_instructions: "Focus on funny moments"
  system_prompt: "..." (existing, optional)
  ...other fields
```

In `api.js`, both `createJobFromURL` and `createJobFromFile` append `custom_instructions` if present in options.

#### Backend Processing

In `analyzer.py`, the `analyze_transcript` function receives the new `custom_instructions` parameter. The instructions are injected into the messages as a second system-level message or appended to the user message:

```python
messages = [
    {"role": "system", "content": final_system_prompt},
    {"role": "user", "content": f"Here is the transcript:\n\n{transcript_text}"},
]
if custom_instructions:
    messages.insert(1, {
        "role": "system",
        "content": f"Additional user instructions:\n{custom_instructions}"
    })
```

#### Storage

- `custom_instructions` stored as a new column on the `JobRecord` model (`custom_instructions TEXT`)
- Returned in the job detail API response so the frontend can display it

### Template Integration

The existing template system (`Save as template` / `Load template`) should include `custom_instructions`:
- When saving a template, include the current custom instructions
- When loading a template, populate the custom instructions field

### Interaction with Existing System Prompt Editor

The two features are complementary:
- **System prompt** (advanced): Replaces the entire system-level instruction set. Project-scoped, versioned.
- **Custom instructions** (simple): Appended as additional guidance. Per-job, not versioned.

When both are provided, the system prompt is used as the base, and custom instructions are added as supplementary guidance. The UI should make this relationship clear:

```
Edit AI prompt (v3)             <-- advanced, replaces system prompt
Custom instructions (optional)  <-- simple, additive
```

### Validation

- Max 500 characters for custom instructions
- No special character restrictions (natural language)
- Backend validates length and strips leading/trailing whitespace
- Empty string treated as no custom instructions

## Component Specifications Summary

| Component | File | Changes |
|---|---|---|
| UploadForm | `frontend/src/components/UploadForm.jsx` | Add `customInstructions` state, preset chips, textarea, include in `buildOptions()` |
| api.js | `frontend/src/api.js` | Append `custom_instructions` to FormData in both create functions |
| JobDetailPage | `frontend/src/pages/JobDetailPage.jsx` | Display custom instructions in metadata row |
| DashboardPage | `frontend/src/pages/DashboardPage.jsx` | Add collapsible instructions input to Quick Create |
| analyzer.py | `backend/app/services/analyzer.py` | Accept and inject `custom_instructions` parameter |
| pipeline.py | `backend/app/services/pipeline.py` | Pass `custom_instructions` through to analyzer |
| db_models.py | `backend/app/db_models.py` | Add `custom_instructions` column to JobRecord |
| jobs route | `backend/app/routes/jobs.py` | Accept and store `custom_instructions` form field |
| models.py | `backend/app/models.py` | No changes needed (custom_instructions is a simple string) |

## Accessibility

- Textarea is properly labeled
- Preset chips are focusable via keyboard (they are `<button>` elements)
- Character count uses `aria-live="polite"` for screen readers
- Color contrast ratios maintained (existing Tailwind palette meets WCAG AA)

## Edge Cases

- **Both system prompt and custom instructions empty**: Use default system prompt, no custom instructions
- **System prompt customized, no custom instructions**: Behave exactly as today
- **Custom instructions only, no system prompt**: Use default system prompt + custom instructions
- **Very long instructions (near 500 char limit)**: Show character counter, disable input at limit
- **Template with custom instructions loaded, then user modifies**: Modified value takes precedence
- **Custom instructions with prompt placeholders ({min_duration})**: These are passed verbatim as user instructions, not template-processed -- this is intentional since custom instructions are natural language
