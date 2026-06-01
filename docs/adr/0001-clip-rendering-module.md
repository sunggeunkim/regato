# ADR 0001 — Clip-rendering module

## Status

Accepted

## Context

Turning a source time range into a captioned, platform-exported clip — extract →
crop → optional caption → optional multi-segment merge → optional audio mix →
optional intro/outro overlays → export per platform → export records — had no
module. It was open-coded inside the pipeline's per-clip processing and
re-implemented across the trim, split, captioned-edit, and merge route handlers,
so a change to cropping, an export preset, or a storage-key layout had to be made
in several places and could only be tested through the full pipeline or an HTTP
endpoint.

## Decision

Introduce `app/services/clip_renderer.py` as the single home for this sequence.

**Interface:**

- `RenderRequest` — `job_id`, `name` (filename stem), `clips_dir`, `source_video`,
  `segments: list[(start, end)]`, `platforms`, and the optional inputs:
  `transcript`, `caption_enabled`, `caption_style`, `audio_config`,
  `overlay_config`, `transition`, `max_export_duration`.
- `RenderResult` — `final_video: Path`, `exports: list[dict]` (the per-platform
  export records: platform/filename/file_size_bytes/download_url), `preview_url`.
- `render_clip(deps, request, *, on_step=None) -> RenderResult` — the full deep
  operation. Single-segment clips skip merge; multi-segment (story) clips stitch.
- `export_video(deps, *, job_id, name, clips_dir, source_video, platforms, ...) ->
  list[dict]` — the export-per-platform-and-records tail, reused by `render_clip`
  and by callers (e.g. merge) that build their own final video.
- `RenderDeps` — the collaborators (the service modules, `run_in_thread`,
  `storage_backend_factory`, `session_maker`, `data_dir`). `PipelineDeps` is
  structurally a superset, so the pipeline passes its own deps directly; route
  callers use `default_render_deps()`.

**Boundaries:**

- The module **owns** threading (`run_in_thread`) and storage-key construction
  (via `storage_keys` builders — no inline f-strings).
- The module does **not** own progress reporting or persistence. Progress is an
  optional `on_step(step, message)` async hook the caller supplies (the pipeline
  maps the semantic steps to its DB status transitions + SSE percentages);
  persistence of the returned export records stays with the caller.

## Consequences

- The pipeline's per-clip processing collapses to: build a `RenderRequest`, call
  `render_clip`, persist the result. The clip-editing handlers and the merge flow
  migrate onto the same module (issues #35, #36, #37), removing four copies of the
  sequence.
- The rendering logic becomes unit-testable through `RenderRequest`/`RenderResult`
  with fake services and no ffmpeg binary.
- Callers that don't render from source (merge concatenates existing clip files)
  use `export_video` for just the export tail.
