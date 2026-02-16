# Testing: Custom LLM Prompt Support

## Overview

Test suite for the custom LLM prompt feature that allows users to provide additional instructions to the LLM when generating clips.

## Test File

`backend/tests/test_custom_llm_prompts.py` -- 26 tests

## Test Categories

### Unit Tests: `_build_system_prompt` Helper (4 tests)

| Test | Description |
|------|-------------|
| `test_default_prompt_with_durations` | Default prompt injects min/max duration values |
| `test_custom_template_with_format_placeholders` | Custom templates with `{min_duration}` and `{max_duration}` |
| `test_custom_template_with_extra_braces` | Templates with other braces fall back to str.replace |
| `test_custom_template_no_placeholders` | Templates without placeholders returned as-is |

### Unit Tests: Analyzer `user_prompt` Integration (3 tests)

| Test | Description |
|------|-------------|
| `test_user_prompt_appended_to_user_content` | user_prompt appended with "Additional instructions" header |
| `test_no_user_prompt_no_additional_instructions` | None user_prompt means no additional section |
| `test_empty_user_prompt_no_additional_instructions` | Empty string user_prompt treated same as None |

### API Tests: Prompt Versions with `user_prompt` (7 tests)

| Test | Description |
|------|-------------|
| `test_create_prompt_with_user_prompt` | Create prompt version with user_prompt, verify persistence |
| `test_create_prompt_without_user_prompt` | Create without user_prompt, returns None |
| `test_list_prompts_includes_user_prompt` | Listing includes user_prompt in each version |
| `test_get_specific_prompt_version_includes_user_prompt` | Get by version number includes user_prompt |
| `test_latest_prompt_default_includes_user_prompt_none` | Default (no versions) returns user_prompt: None |
| `test_prompt_user_prompt_too_long` | 2001+ chars rejected with 422 |
| `test_prompt_user_prompt_at_max_length` | Exactly 2000 chars accepted |

### API Tests: Job Creation with `user_prompt` (6 tests)

| Test | Description |
|------|-------------|
| `test_job_creation_with_user_prompt` | Job with user_prompt stores and returns it |
| `test_job_creation_without_user_prompt` | Job without user_prompt returns None |
| `test_job_user_prompt_too_long` | 2001+ chars rejected with 400 |
| `test_job_user_prompt_at_max_length` | Exactly 2000 chars accepted |
| `test_job_user_prompt_excluded_in_manual_mode` | Manual mode sets user_prompt to None |
| `test_job_list_includes_user_prompt` | Job listing includes user_prompt field |

### DB Model Tests (5 tests)

| Test | Description |
|------|-------------|
| `test_prompt_preset_model` | PromptPreset can be created with is_global=True |
| `test_prompt_preset_user_scoped` | PromptPreset supports user-scoped presets |
| `test_prompt_version_user_prompt_field` | PromptVersion model supports user_prompt |
| `test_prompt_version_user_prompt_nullable` | PromptVersion user_prompt is nullable |
| `test_job_record_user_prompt_field` | JobRecord model supports user_prompt |

### Constants Tests (1 test)

| Test | Description |
|------|-------------|
| `test_max_user_prompt_length_constant` | MAX_USER_PROMPT_LENGTH is 2000 |

## Running Tests

```bash
# Run only custom LLM prompt tests
cd backend && uv run pytest tests/test_custom_llm_prompts.py -v

# Run full suite
cd backend && uv run pytest tests/ -v
```

## Results

- All 26 tests pass
- No regressions in existing 257 tests (283 total pass)

## Coverage Summary

- **Prompt version CRUD**: Full coverage of create, list, get, get-latest with user_prompt field
- **Job creation**: Covers user_prompt storage, validation, manual mode exclusion, listing
- **Validation**: Length limits (2000 chars max) tested at boundary values
- **Analyzer**: User_prompt appended to user message content, empty/None handling
- **DB models**: PromptPreset, PromptVersion, JobRecord user_prompt field support
