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
| 4 | Scene detection + LLM | PR Open | backend-engineer + frontend-engineer | `feature/scene-detection` | [PR #4](https://github.com/sunggeunkim/regato/pull/4) | 39 scene + 320 total passing |
| 5 | Custom LLM prompts | MERGED | backend-engineer + frontend-engineer | `feature/custom-llm-prompts` | [PR #2](https://github.com/sunggeunkim/regato/pull/2) (merged) | 34 passing |

**Milestone: 2 of 5 features merged. Feature 4 PR open for review. Features 2 and 3 queued.**

## Merged PRs

### PR #2: Custom LLM Prompt Support (Feature 5) -- MERGED
- **Merged:** 2026-02-16T06:15:40Z
- **Branch:** `feature/custom-llm-prompts` -> `master`
- **Tests:** 34 passing

### PR #3: Unified Clip Export (Feature 1) -- MERGED
- **Merged:** 2026-02-16T06:16:03Z
- **Branch:** `feature/unified-export-ui` -> `master`
- **Tests:** 8 passing

## Open PRs

### PR #4: Scene Detection and LLM Scene Selection (Feature 4)
- **Branch:** `feature/scene-detection` -> `master`
- **URL:** https://github.com/sunggeunkim/regato/pull/4
- **Stats:** +2,954 / -683 across 19 files
- **Tests:** 39 scene-specific + 320 total passing
- **Status:** Open, awaiting review

## Remaining Merge Order

1. **Feature 4 PR #4** -- Open, awaiting review and merge
2. **Feature 2 PR** -- After implementation complete
3. **Feature 3 PR** -- After Feature 2 merges

## Feature Details

### Feature 1: Unified Clip Export -- COMPLETE
Merged to master via PR #3. Universal platform preset (H.264, 1080x1920, 8Mbps, AAC 192k, 30fps) with unified download UI.

### Feature 2: Clip Cutting and Editing
**Status:** Implementation assigned, starts after Feature 4 merges
- Backend: backend-engineer (trim re-extraction, split endpoint, preview, thumbnails)
- Frontend: frontend-engineer (ClipEditor.jsx, Timeline.jsx)
- Design doc: `docs/design-clip-editing.md` (committed)

### Feature 3: Clip Merging
**Status:** Design complete, blocked by Feature 2
- Design doc: `docs/design-clip-merging.md` (committed)
- Implementation starts after Feature 2 completes

### Feature 4: Scene Detection + LLM Scene Selection
**Status:** PR #4 open for review
**Branch:** `feature/scene-detection` (rebased on master, pushed to origin)
- Backend: PySceneDetect integration (AdaptiveDetector, ContentDetector), scene mode in jobs API, detect-scenes endpoint, thumbnail extraction
- Frontend: SceneViewer.jsx component, scene mode in UploadForm, SceneViewer in JobDetailPage, API functions
- Tests: 39 scene-specific tests + 320 total suite passing
- Docs: design-scene-detection.md, backend-scene-detection.md, frontend-scene-detection.md, research-scene-detection.md

### Feature 5: Custom LLM Prompts -- COMPLETE
Merged to master via PR #2. PromptPreset CRUD, user_prompt integration, 34 tests, frontend UI.

## Active Work

| Task | Owner | Status | Notes |
|------|-------|--------|-------|
| #4 Scene detection | all | PR #4 open | Awaiting review and merge |
| #2 Clip editing | backend + frontend | Assigned, waiting | Starts after Feature 4 merges |
| #3 Clip merging | TBD | Blocked by #2 | |

## Team Assignments

| Role | Current Work | Next Up |
|------|-------------|---------|
| frontend-engineer | Awaiting PR #4 merge | Feature 2 frontend |
| backend-engineer | Awaiting PR #4 merge | Feature 2 backend |
| uiux-designer | Design docs complete | Feature 2 implementation guidance |
| researcher | Complete | Available |
| qa-engineer | Feature 4 tests done (39 tests) | Feature 2 tests |
| program-manager | PR #4 coordination | Feature 2 kickoff |

## Git Protocol (MANDATORY)

Due to shared working directory constraint:
1. **NO branch switching** without team-wide coordination
2. **Commit ALL work immediately** -- no uncommitted changes ever
3. **Announce** before any git operation that affects working directory
4. **Current branch:** `feature/scene-detection` -- do not switch without coordination

## Risks

1. **Shared working directory** -- Strict protocol in effect. Any violation destroys uncommitted work.
2. **Feature 3 blocked by Feature 2** -- Merging cannot start until editing completes.
