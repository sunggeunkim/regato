# ADR 0006 - the preview is the finished clip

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

**It stays a copy under a fixed name rather than a pointer at whichever file the render finished with.**
Pointing `preview_url` at the last stage's output would cost nothing per render, but it would make the preview URL depend on how the clip happens to be configured - `_merged.mp4` for a plain clip, `_mixed.mp4` with music, `_overlaid.mp4` with an intro.
Every stored `preview_url`, and every caller that resolves one, would then have to know which stage ran last.
One name, `{clip}_captioned.mp4`, means one URL whatever the clip is made of.

**The cost lands only on clips that have music or overlays.**
A clip with neither ends its render on the same file it did before and pays no copy it was not already paying.

## Consequences

The clip-versions endpoint migrates its "Original" version from `{clip}_captioned.mp4`, so that version is now the finished clip too.
That is the intended reading: "Original" means the clip as first rendered, and the clip as first rendered includes its music and its overlays.

Both stages the preview can now come from already write faststart output - `audio_mixer.mix_audio` and `overlay.apply_overlays` both pass `FASTSTART_ARGS`.
The preview therefore still reports its duration before it has fully downloaded, which is what ADR-adjacent work on faststart was protecting.

The edit base is untouched.
A later captioned edit is still burned from `{clip}_cropped.mp4` - the clip's video without captions, music or overlays - because a re-encode has to start from a clean picture, not from a decorated one.
See ADR 0004.
