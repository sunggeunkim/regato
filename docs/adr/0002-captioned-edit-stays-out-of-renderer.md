# ADR 0002 — generate-captioned-edit stays outside the Clip-rendering module

## Status

Accepted

## Context

ADR 0001 introduced the Clip-rendering module (`render_clip`), which turns
**source time ranges** into a captioned, **platform-exported** clip
(extract → crop → caption → merge → export-per-platform → records). Issue #34's
follow-ups migrated the trim, split, and merge callers onto it.

The `generate-captioned-edit` endpoint was the remaining candidate (issue #36).
On inspection it does something fundamentally different from `render_clip`:

- It starts from an **already-cropped** clip file (downloads `clip_cropped`),
  not from the source video — there is no extract/crop step to share.
- It burns captions with a **single `captioner.burn_captions` call** and copies
  the cropped file as a "clean" version — not a per-segment caption flow.
- Its output is a **direct upload of the captioned/clean files under versioned
  filenames** (e.g. `clip_001_captioned_<name>.mp4`) with **no per-platform
  encoding** — it does not use the export-per-platform tail at all.
- The bulk of the handler is version-metadata / versioned-transcript /
  versioned-caption-style bookkeeping that is specific to this endpoint.

## Decision

Do **not** route `generate-captioned-edit` through the Clip-rendering module.

The only overlap with `render_clip` is the single `captioner.burn_captions`
call, which the endpoint already delegates to the captioner module (the seam
established in #23). There is no multi-step orchestration to extract, and the
endpoint neither renders from source nor exports per platform.

Forcing it through `render_clip` would require adding a "caption an existing
cropped file, no platform export, versioned filenames" mode that no other caller
needs — over-parameterizing the module and making it shallower, the opposite of
the deepening #34 set out to achieve.

## Consequences

- `generate-captioned-edit` keeps its current shape: download cropped →
  `captioner.burn_captions` (when enabled; default: `true`) → copy clean →
  version bookkeeping.
- The rendering module's interface stays focused on render-from-source-and-export.
- A future architecture review should not re-suggest this migration.

## Notes

- The decision still stands, but the "downloads `clip_cropped`" mechanic above
  has since changed: the endpoint now starts from the file the clip records as
  its uncaptioned whole-clip video, rather than from a name built by convention.
  See ADR 0004.
- An unrelated latent bug was observed here and left out of scope: the
  `burn_captions` request flag was read but never gated the caption burn. It was
  filed as issue #42 and has since been fixed - the flag now gates the burn, and
  a version created with `burn_captions: false` has a null `captioned_filename`
  and a null `captioned_url`. Pinned by `backend/tests/test_burn_captions_flag.py`.
