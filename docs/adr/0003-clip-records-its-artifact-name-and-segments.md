# ADR 0003 - a clip records its own artifact name and segments

## Status

Accepted

## Context

A `ClipRecord` did not know two things about itself that its consumers needed.

**Its file name.**
The base name of a clip's files on disk and in the object store was recomputed at each call site as `clip_{index + 1:03d}`.
That derivation is mode-specific and wrong for story mode, where the renderer writes `story_001`.
Re-render, delete and merge therefore addressed files nothing pointed at.
Trimming a story clip returned 200 and silently changed nothing, deleting one left every file behind on disk and in the object store, and merging story clips failed outright with "No clip file found".
The derivation existed at roughly a dozen call sites, which is exactly why it drifted from the one place that actually chose the name.

**Its shape in the source timeline.**
A clip stored only `start_time`, `end_time` and `duration`.
A story clip is assembled from several disjoint ranges, so the moment it was rendered it forgot the gaps between them.
Nothing downstream could reconstruct them, because the hull and the total duration do not determine where the cuts fell.

## Decision

Store both as columns on `ClipRecord`, and expose each through exactly one accessor.

**`artifact_name` is data, not a derivation.**
The renderer records the name it actually used.
Deriving the name is the thing that caused the defects, so it stopped being a computation and became a fact the clip carries.
`ClipRecord.resolved_artifact_name` is the single accessor, and it holds the fallback to the old `clip_NNN` convention for rows written before the column existed.
The fallback lives inside the accessor so that no consumer ever branches on whether a clip is legacy.

**`segments` is a JSON column, not a child table.**
Segments are always read as a whole and never queried across, so a child table would buy join cost and a second write path for no query it enables.
It also matches how `manual_segments`, `caption_style` and `story_config` are already stored in this codebase.
`ClipRecord.resolved_segments` is the single accessor, with the same in-accessor fallback: a row predating the column reports its hull as one segment.

**Every clip carries a segment list, single-range clips included.**
A standard clip gets a one-entry list rather than an empty one or a null.
A shape that only some rows have is a shape every consumer has to branch on, and those branches are where the next version of this bug would live.

**`start_time`/`end_time` remain the hull; `duration` remains the sum.**
For a multi-segment clip, `duration` is therefore strictly less than `end_time - start_time`.
This is deliberate rather than an inconsistency to clean up: the clip library, sorting and the A/B comparison views read those three fields and keep working untouched.
Treating the two as interchangeable fails silently in both directions.
Rendering the hull instead of the segments reintroduces the footage the story deliberately cut, and trusting `end_time - start_time` as the length overstates a multi-segment clip.
Callers asking "how long is this clip" want `duration`.
Callers positioning the clip against the source timeline want the hull.
Callers that need the actual ranges want `resolved_segments`, and there is no fourth answer.

## Consequences

- Re-render, delete and merge address the files the clip actually has, for story clips as well as standard ones.
  The one exception is split, which still names its halves from an index; see the last point below.
- The ordered ranges of a story clip survive rendering, so a multi-segment clip stays editable as the thing it is.
- `ClipOut` gained a `segments` field, which is a deliberate response-contract change; `test_response_schemas.py` pins the exact key set and was updated with it.
- One site still reconstructs a name from an integer index rather than from a clip record: split's naming of the two halves.
  It works on a half described by an index rather than on the clip itself, so it is tracked separately as issue #66.
  The consequence is live for story clips: splitting one re-renders the original half into `clip_NNN` files while that clip's record still names `story_NNN`, so its preview keeps playing the pre-split video and deleting it later leaves the new files behind.
