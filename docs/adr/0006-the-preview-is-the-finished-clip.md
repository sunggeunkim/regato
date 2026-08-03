# ADR 0006 - the preview is the finished clip, and has a file of its own

## Status

Accepted

## Context

A clip render is a sequence: extract, crop, caption, merge, mix in background music, add intro and outro overlays, export per platform.
The preview - the file `preview_url` resolves to, and the only version of a clip most people ever watch - was snapshotted immediately after the merge.

The music mix and the overlay stage both run after that point, and each replaces the final video.
Nothing refreshed the preview from the result, so the preview was always the render as it stood before either had run.
Someone who added a music track and an intro saw a preview with no music and no intro, and the only way to check that either had been applied was to download an export - which is the exact step the preview exists to save.

That reads as a failure rather than as an omission.
A preview that plays silently is indistinguishable from a mix that did not work.

Whether this was a defect at all was a genuine question rather than an oversight.
There is a real argument for the old behaviour: the preview is a fast check on framing and captions, and refreshing it after every stage means copying a file that can be a quarter of a gigabyte one more time per clip.

## Decision

**The preview is the finished clip.**
It is snapshotted after the overlay stage rather than after the merge, so it carries the music and the intro and outro exactly as the exports do.

**The preview gets a file of its own, `{clip}_preview.mp4`.**
It used to share `{clip}_captioned.mp4` with the clip's body - the captioned render before any decoration - and that was fine for exactly as long as the two were the same video.
The moment the preview started meaning "the finished clip" they stopped being the same thing, and everything reading the shared name got the wrong one.

The compilation feature is where that bites.
`_run_merge_pipeline` stitches whole clips end to end and takes each one from `{clip}_captioned.mp4`.
Handed decorated clips it would play the intro card once per clip and bake each clip's background music into its own segment, which is not a compilation of the clips - it is a compilation of their title sequences.
An intro belongs to the clip it introduces, not to every clip in a sequence.

So the render now writes both, under names that say which is which:

- `{clip}_captioned.mp4` - the clip's **body**: captioned, carrying the clip's transition, undecorated. What a compilation stitches, and what the clip-versions endpoint migrates as "Original".
- `{clip}_preview.mp4` - the **finished clip**: the body plus music and overlays. What `preview_url` points at.
- `{clip}_cropped.mp4` - the **edit base**: no captions either. What a later re-caption is burned from, per ADR 0004.

**Each is written under one name whatever the clip's segment shape**, for the same reason ADR 0004 gives for the edit base: a caller that wants one of these files should never have to work out its name from the number of segments.

**The preview stays a copy under a fixed name rather than a pointer at whichever file the render finished with.**
A pointer would cost nothing per render, but the file it named would change with how the clip happens to be configured - `_merged.mp4` plain, `_mixed.mp4` with music, `_overlaid.mp4` with an intro - and those are working files that `_clear_previous_intermediates` deletes at the start of the next render.
Pointing the preview at one would take the preview away for the whole time a re-render runs, and for good if it fails.

## Consequences

Every render pays one extra copy, for the preview.
That is the cost the alternative reading of this issue was protecting against, and it is accepted: a preview nobody can trust is worth less than the disk it saves.

Clips rendered before this change have no `_preview.mp4` and a `preview_url` still naming `_captioned.mp4`.
Both keep working - that file is still written, and still holds the same undecorated body it always did.
Only the decoration is missing, which is exactly what those clips have always shown.
The clip card falls back to the old name when a clip has no `preview_url`.

The endpoints that re-render a clip - trim and split - now write `preview_url` back to the record from the render result, rather than leaving it naming whatever the previous render was called.
This is the same rule as ADR 0004: a record names the file the render actually wrote.

Both stages the preview can come from already write faststart output - `audio_mixer.mix_audio` and `overlay.apply_overlays` both pass `FASTSTART_ARGS` - so the preview still reports its duration before it has fully downloaded.
