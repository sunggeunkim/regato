# ADR 0004 - a clip records the video it was rendered to, and a leftover is never an input

## Status

Accepted

## Context

Three endpoints re-encode an existing clip: `generate-captioned-edit` burns captions into a named version, and `re-caption` and `edit-transcript` re-export the clip per platform.
All three start from the same thing - the clip's whole video, cropped, without captions - and all three named that file by convention, as `{artifact_name}_cropped.mp4`.

The renderer only ever wrote a file under that name for a clip that is a single range.
A clip made of several ranges was rendered as `{name}_seg00_cropped.mp4` per segment plus `{name}_merged.mp4`, and nothing under the plain name.
So for a story clip, a clip trimmed into several ranges, or the many-ranged half of a split, the convention named either nothing or the wrong file.

Naming nothing produced a 400.
Naming the wrong file was the real defect.
A clip that had been rendered once as a single range and later re-trimmed into several still had the old single-range file sitting under the plain name, because nothing cleaned it up.
The endpoint found it, burned captions timed for the current multi-segment clip onto footage from the previous shape, and returned 200.
The user got a finished-looking video whose captions do not match its audio, with no error anywhere.

This is the same failure ADR 0003 described for `artifact_name`: a name recomputed at the call site drifts from the one place that actually chose it.
Here it drifted along a second axis - the clip's segment shape - and the drift was invisible because a plausible file happened to be in the way.

## Decision

**A clip records the video it was rendered to.**
`ClipRecord.edit_base_filename` is written by whatever produced the clip - the pipeline, trim, or either half of a split - from `RenderResult.edit_base`, the path the render actually wrote.
`ClipRecord.resolved_edit_base_filename` is the single accessor, and `routes/clips.py::_require_edit_base` is the single place a request turns it into a file.

**Every render writes one uncaptioned video for the whole clip, whatever its segment shape.**
A single-range clip already had one: its crop.
A multi-segment render now stitches its per-segment crops into the same `{name}_cropped.mp4`.
That is one extra merge pass per multi-segment render, and it is worth paying: without it no file holds the clip as a viewer sees it minus captions, and the only way to caption the clip later is to guess.
The one case that costs nothing extra is a clip with captions off that asked for a plain cut, where the same stitch is also the final video.

**That stitch is always a plain cut, whatever transition the clip carries.**
The file exists to run on the clip's nominal timeline - the plain sum of its segment durations - because that is the only timeline the stored transcript can be rebased onto.
`routes/clips.py::_rebase_to_clip_timeline` offsets each word by the durations of the segments that play before it, which assumes the segments were butt-joined.
A crossfade eats `fade_duration` (0.5s by default) of running time at every join, so a crossfaded base with those word timings drifts late by half a second after the first join and further behind at every further join.
A story clip crossfades by default, so this would have been the common case, and it is the same silent-wrong-output failure this whole decision is about, only smaller: a version that plays and looks finished, with captions that do not line up with the audio.
The alternative - recording the clip's transition and fade duration and subtracting them in the rebase - was rejected as more moving parts for a worse outcome, since it makes every future caption path depend on getting merger arithmetic right.

**The final video always carries the clip's transition, and that is a separate file from the edit base whenever the two would differ.**
The edit base is the crops, cut together, for the caption path.
The final video is what a viewer watches, so it keeps whatever transition the clip asked for.
A multi-segment render therefore merges a second time into `{name}_merged.mp4` when captions were burned - the inputs are then the captioned segments rather than the bare crops - or when the transition is anything other than a cut, even with captions off.
Only a captions-off clip that asked for a plain cut gets both jobs out of one stitch.
Skipping the second pass for a captions-off crossfading clip would hand the user butt-joined segments where the clip asked for fades, with no error - a silent loss of what they chose, which is the failure mode this whole decision exists to remove.

Neither pass is redundant: they take different inputs, or different joins, or both.
The cheaper shape - merge once, then burn captions once onto the merged file - was considered and not taken.
It needs the burn to rebase word timings onto the merged timeline, which is precisely what goes wrong under crossfade, and it changes the caption path for every clip in the pipeline rather than fixing only this bug.

**A leftover from a previous render is never an input.**
The legacy fallback in the accessor applies only to a clip that is a single range, which is the one shape the old convention was ever true for.
A multi-segment clip with nothing recorded resolves to `None`, and every consumer answers 409 telling the user to re-render.
Refusing is the point: an error a user can act on beats a video they cannot tell is wrong.
There is deliberately no "use it if it is there" branch, because the file being there is exactly the condition under which the bug fires.

**A re-render clears the previous render's intermediates.**
`render_clip` deletes this clip's `_raw`, `_seg??_*`, `_merged`, `_mixed` and `_overlaid` files before it starts.
A render is free to produce fewer segments than the one before it, and what the earlier one left is not part of the clip any more.
Finished files are left alone - the per-platform exports, the saved versions and the preview are either rewritten by this render or belong to the user, and clearing them up front would take them away for the whole time the render runs, and for good if it fails.
The clip's `_cropped.mp4` is likewise left in place rather than deleted first, so a render that fails halfway leaves the clip exactly as it was rather than stripped of its video.

## Consequences

- A story clip, a clip trimmed into several ranges, and the many-ranged half of a split can all be captioned and re-exported, from their own video.
- Clips rendered before this shipped keep working if they are a single range, and are refused with an actionable message if they are not. Re-rendering one fixes it, because the re-render records the file.
- Multi-segment renders cost one extra merge pass, except for a captions-off clip that asked for a plain cut, where the edit base is also the final video.
- A captioned version rendered from a crossfading clip's edit base has hard cuts where the preview crossfades. That is a deliberate trade: correct captions over matching transitions. The preview itself is unaffected - its captions are burned per segment before the merge, so they stay locked to their frames whatever the transition.
- The clip-merge pipeline reads the same recorded file. A clip that records nothing falls straight through to its raw extracted video rather than to a `_cropped.mp4` by convention, for the same reason every other consumer refuses it.
- `{name}_cropped.mp4` now means "this clip's whole video, cropped, no captions" for every clip, rather than "the crop, if this clip happens to be one range".
- The stale-input rule is applied to all three consumers, not just the one the bug was reported against, since all three read the same file for the same purpose.
