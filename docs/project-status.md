# Regato Features - Project Status

**Last Updated:** 2026-02-16
**Team:** regato-features
**Goal:** Implement 5 new features from features_000.md

## Overall Progress

| # | Feature | Status | Owner | Branch | PR | Tests |
|---|---------|--------|-------|--------|----|-------|
| 1 | Unified clip export | MERGED | frontend-engineer | `feature/unified-export-ui` | [PR #3](https://github.com/sunggeunkim/regato/pull/3) (merged) | 8 passing |
| 2 | Clip cutting and editing | Implementation Assigned | backend-engineer + frontend-engineer | TBD | -- | None |
| 3 | Clip merging | Design Only (blocked by #2) | TBD | -- | -- | None |
| 4 | Scene detection + LLM | In Progress | backend-engineer + frontend-engineer | `feature/scene-detection` | -- | 27 passing |
| 5 | Custom LLM prompts | MERGED | backend-engineer + frontend-engineer | `feature/custom-llm-prompts` | [PR #2](https://github.com/sunggeunkim/regato/pull/2) (merged) | 34 passing |

**Milestone: 2 of 5 features merged to production.** Feature 4 in active development. Features 2 and 3 queued.

## Merged PRs

### PR #2: Custom LLM Prompt Support (Feature 5) -- MERGED
- **Merged:** 2026-02-16T06:15:40Z
- **Branch:** `feature/custom-llm-prompts` -> `master`
- **Tests:** 34 passing

### PR #3: Unified Clip Export (Feature 1) -- MERGED
- **Merged:** 2026-02-16T06:16:03Z
- **Branch:** `feature/unified-export-ui` -> `master`
- **Tests:** 8 passing

## Remaining Merge Order

1. **Feature 4 PR** -- After frontend complete (backend committed, frontend in progress)
2. **Feature 2 PR** -- After implementation complete
3. **Feature 3 PR** -- After Feature 2 merges

## Feature Details

### Feature 1: Unified Clip Export -- COMPLETE
Merged to master via PR #3. Universal platform preset (H.264, 1080x1920, 8Mbps, AAC 192k, 30fps) with unified download UI.

### Feature 2: Clip Cutting and Editing
**Status:** Implementation assigned, starts after Feature 4
- Backend: backend-engineer (trim re-extraction, split endpoint, preview, thumbnails)
- Frontend: frontend-engineer (ClipEditor.jsx, Timeline.jsx)
- Design lead: uiux-designer (regenerating design doc)

### Feature 3: Clip Merging
**Status:** Design complete, blocked by Feature 2
- Implementation starts after Feature 2 completes

### Feature 4: Scene Detection + LLM Scene Selection
**Status:** In Progress
**Branch:** `feature/scene-detection` (commit 3386005)
- Backend committed: PySceneDetect integration, scene mode in jobs API, 27 tests
- Frontend (Task #16): In progress by frontend-engineer
- Still needs: Frontend UI completion, PR creation

### Feature 5: Custom LLM Prompts -- COMPLETE
Merged to master via PR #2. PromptPreset CRUD, user_prompt integration, 34 tests, frontend UI.

## Active Work

| Task | Owner | Status | Notes |
|------|-------|--------|-------|
| #4 Scene detection backend | backend-engineer | Committed | Pivots to Feature 2 next |
| #16 Scene detection frontend | frontend-engineer | In progress | Pivots to Feature 2 next |
| #2 Clip editing | backend + frontend engineers | Assigned, waiting | After Feature 4 |
| #3 Clip merging | TBD | Blocked by #2 | |
| Design doc regeneration | uiux-designer | In progress | design-clip-editing.md |

## Team Assignments

| Role | Current Work | Next Up |
|------|-------------|---------|
| frontend-engineer | Task #16 (scene detection frontend) | Feature 2 frontend |
| backend-engineer | Feature 4 backend done | Feature 2 backend |
| uiux-designer | Regenerating design-clip-editing.md | Feature 2 implementation guidance |
| researcher | Complete | Available (PySceneDetect tuning, xfade research) |
| qa-engineer | Task #17 complete (PRs merged) | Feature 4 tests, Feature 2 tests |
| program-manager | Status tracking, git protocol enforcement | Feature 2 coordination |

## Git Protocol (MANDATORY)

Due to shared working directory constraint:
1. **NO branch switching** without team-wide coordination
2. **Commit ALL work immediately** -- no uncommitted changes ever
3. **Announce** before any git operation that affects working directory
4. **Current branch:** `feature/custom-llm-prompts` -- do not switch

## Risks

1. **Shared working directory** -- Strict protocol in effect. Any violation destroys uncommitted work.
2. **Lost design docs** -- `design-clip-editing.md` being regenerated. Other lost docs (research, design for F3/F4) deferred.
3. **Feature 3 blocked by Feature 2** -- Merging cannot start until editing completes.
