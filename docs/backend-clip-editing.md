# Backend: Clip Editing (Feature 2)

## Overview

Clip editing adds enhanced video re-processing capabilities to existing clips. Users can trim clips with full pipeline re-processing, split clips into two parts, access source videos for editor preview, and extract individual frames.

Editing a clip also keeps a history: a user can save the current edits as a named version, list what has been saved, read one back, choose which one the editor previews, and delete one. That is described under [Clip versions](#clip-versions).

## API Endpoints

### Enhanced Trim - `POST /api/clips/{clip_id}/trim`

Re-renders a clip from the source ranges the caller asks for, with full re-processing (re-extract, re-crop, re-caption, re-export).

The body takes one of two shapes.
A single range, as before:
```json
{
  "start_time": 15.0,
  "end_time": 35.0
}
```

Or an ordered list of ranges, which are stitched into one clip in the order given:
```json
{
  "segments": [
    {"start": 15.0, "end": 22.0},
    {"start": 40.0, "end": 48.0}
  ]
}
```

**Validation:**
- Exactly one shape: a body carrying both `segments` and `start_time`/`end_time` is rejected rather than given a precedence rule
- With the scalar shape, both `start_time` and `end_time` are required
- Every start and end must be a finite number, every start must be 0 or greater, and every end must be greater than its start
- `segments` must be a non-empty list of at most 50 `{start, end}` objects
- Segments must be ordered and must not overlap: the renderer stitches them in the order given, so an unordered or overlapping list would silently duplicate or drop footage
- Minimum clip duration is 1 second, applied to the sum across segments rather than to each one, so a clip built from several short beats is allowed
- Source video must exist on disk or in R2

**Response:**
```json
{
  "id": "clip-uuid",
  "start_time": 15.0,
  "end_time": 48.0,
  "duration": 15.0,
  "segments": [
    {"start": 15.0, "end": 22.0},
    {"start": 40.0, "end": 48.0}
  ],
  "status": "trimmed",
  "exports": [
    {
      "platform": "instagram",
      "filename": "clip_001_instagram.mp4",
      "file_size_bytes": 1234567,
      "download_url": "/api/clips/job-id/clip_001_instagram.mp4"
    }
  ]
}
```

**Processing pipeline:**
Re-rendering runs through `services/clip_renderer.render_clip` (extract -> crop -> export per platform, uploading artifacts to object storage when configured; captions are skipped, since subtitles are a separate download), followed by an update of the clip's metadata and export records in the database.

Rendered files are written under the clip's own recorded artifact name (`ClipRecord.resolved_artifact_name`, e.g. `clip_001` for a standard clip or `story_001` for a story clip), not a name recomputed from the clip index - a story clip trims its real files rather than silently re-rendering nothing.

Trimming replaces the clip's segment list with the ranges the request asked for, so a multi-segment story clip can be edited as the multi-segment thing it is.
The clip is stored with `start_time`/`end_time` as the hull of those ranges and `duration` as their sum, per [ADR 0003](adr/0003-clip-records-its-artifact-name-and-segments.md); for a multi-segment clip the duration is therefore strictly less than `end_time - start_time`.

### Clip Transcript - `GET /api/clips/{clip_id}/transcript`

Returns the words spoken inside the clip, taken from the clip's own edited transcript when one exists and from the job transcript otherwise.
A word counts as inside the clip when it overlaps one of the clip's segments, so for a multi-segment clip the dialogue in the gaps - footage the viewer never hears - is left out.
Times are absolute source-video times.

### Subtitle Download - `GET /api/clips/{clip_id}/subtitle?format=srt|vtt`

Returns the same words as a subtitle file, with the times mapped onto the rendered clip's own timeline.
The rendered clip has the gaps removed, so each word is offset by the total duration of the segments that play before its own rather than by the clip's start time.
A word overhanging the edge of a segment is trimmed to that segment, since only the part inside it is played.
A clip's segments need not run in source-time order - manual grouping can put a later moment first - so both the transcript and the subtitles follow playback order rather than source time.
Caption burn-in (`POST /api/clips/{clip_id}/generate-captioned-edit`) uses the same gathering and rebasing, so burned-in captions and downloaded subtitles agree.

This behaviour is covered by `backend/tests/test_clip_segment_transcript.py`.

### Re-encoding a clip needs to know which file holds its video

Three endpoints re-encode an existing clip, and all three start from the same file - the clip's whole video, cropped, without captions:

- `POST /api/clips/{clip_id}/generate-captioned-edit`
- `POST /api/clips/{clip_id}/re-caption`
- `POST /api/clips/{clip_id}/edit-transcript`

Each render records the file it wrote, and these endpoints read that record rather than guessing a name.
When the clip does not record one and is not a single range, all three return **409** with a message telling the caller to re-render the clip.
That happens for a clip made of several ranges that was rendered before the file was recorded: there is genuinely no way to tell which file holds its video, and the plausible-looking candidate on disk is a leftover from a render of a different shape.
The request itself is fine, which is why it is a 409 and not a 400 - the clip's state is what is wrong, and re-rendering the clip fixes it for good.

See `docs/adr/0004-a-clip-records-the-video-it-was-rendered-to.md`.

### Split - `POST /api/clips/{clip_id}/split`

Splits a clip into two separate clips at a point on the rendered clip. The original clip is updated to the first half, and a new clip record is created for the second half.

**Request body:**
```json
{
  "clip_offset": 25.0
}
```

`clip_offset` is a position on the clip as it plays: seconds from the start of the rendered video, running to the clip's duration.
It is not a moment in the source video.

That distinction only matters for a clip made of several ranges, but for those it is the difference between a question with one answer and a question with none.
A source moment can sit in a gap the clip does not contain, and for a clip arranged to play a later moment first, one source moment sits before one range and after another at the same time.
Every position on the rendered clip belongs to exactly one range however the ranges are arranged, so there is nowhere to ask about that the endpoint has to refuse.

Sending `split_time`, the source-time form this replaced, is a **400** naming what took its place.
The two were never accepted together: the same number means different things in each, so a caller that had not been updated would have been silently misread.

**Validation:**
- `clip_offset` is required, and must be a finite number
- Must be at least 1 second after the start of the rendered clip
- Must be at least 1 second before its end
- Each half must keep at least 1 second of footage, measured as the sum of the ranges it keeps

The bounds are measured on footage kept, not on the span the clip covers.
A clip whose ranges sit far apart can span minutes while playing seconds, and it is the seconds a viewer watches that decide whether a half is worth having.
The first half keeps exactly `clip_offset` seconds and the second keeps the rest, which is why the margin at each end and the minimum a half must keep are necessarily the same number.

**Response:**
```json
{
  "status": "split",
  "clips": [
    {
      "id": "original-clip-id",
      "index": 0,
      "start_time": 10.0,
      "end_time": 25.0,
      "duration": 15.0,
      "exports": [...]
    },
    {
      "id": "new-clip-id",
      "index": 2,
      "start_time": 25.0,
      "end_time": 40.0,
      "duration": 15.0,
      "exports": [...]
    }
  ]
}
```

The new clip:
- Gets index = max(existing indices) + 1
- Inherits title with " (part 2)" suffix, description, virality_score, reasoning
- Gets rendered like the first half: extract, crop and export per platform, with captions skipped since subtitles are a separate download

Each half is rendered under the artifact name its own record carries, per [ADR 0003](adr/0003-clip-records-its-artifact-name-and-segments.md): the original half keeps the name it already had, and the new half records the name it is minted with.
So the original half's preview plays the freshly rendered video rather than the pre-split one, for a story clip as well as a standard one.

Each half keeps the ranges of the original clip that fall on its side of the split point, and the range containing the split point is cut in two.
Sides are decided by playback order rather than by source time: the ranges are walked in the order the clip plays them, accumulating footage, and the one the offset lands in is the one that gets cut.
Both halves keep the order the user arranged, so a clip that plays out of source order splits into two halves that do too.
A single-range clip therefore gives two single-range halves, and a multi-segment clip gives halves that can each carry several ranges.

In the response, `start_time` and `end_time` are the hull of a half: the earliest start and the latest end of its ranges.
`duration` is the sum of those ranges.
For a half with more than one range the two differ, because the hull spans gaps that the clip does not include.

### Source Video - `GET /api/jobs/{job_id}/source-video`

Serves the original source video for editor preview.

- Streams from the object store when one is configured, honouring the request's `Range` header
- Falls back to local file serving
- Returns 404 if source video not found

The response carries no filename, deliberately.
A filename makes it an attachment, and a browser saves an attachment instead of playing it, so the editor's player gets a download and reports no duration.
The editor needs that duration: it is what a new segment is clamped against, and without it adding one is refused rather than guessed at.

### Frame Extraction - `GET /api/jobs/{job_id}/frame?t={seconds}`

Extracts a single JPEG frame at the given timestamp from the source video.

**Query parameters:**
- `t` (float): Timestamp in seconds (must be non-negative, defaults to 0)

**Response:** JPEG image file

Extracted frames are cached in `data/jobs/{job_id}/frames/`.

## Clip versions

A version is a named snapshot of one clip's edits: the rendered video, the transcript the captions were built from, the caption style, and the source ranges the clip covered at the time.
Saving a version does not change the clip record.
It writes new files alongside it and records an entry describing them, so an earlier set of edits can be played back or restored later.

All of a clip's versions live in a single JSON file, `{artifact_name}_versions.json`, in the job's `clips` directory and under the matching object-storage key (`storage_keys.clip_versions`).
`{artifact_name}` is the clip's own recorded name (`ClipRecord.resolved_artifact_name`, e.g. `clip_001` or `story_001`), so a story clip's versions are filed under the name its files actually use.
When the file does not exist yet, the backend behaves as if it held an empty list and no active version.

Every version endpoint below resolves the clip, then the clip's job, and returns 404 "Clip not found" when either is missing or the caller cannot access the job.

### The version metadata file

```json
{
  "versions": [ ... ],
  "active_version": "Punchier open"
}
```

`active_version` is the name of the version the editor previews by default.
It is the name of a version in the list, or `null` when there are none.

A version entry looks like this:

```json
{
  "name": "Punchier open",
  "created_at": "2026-05-04T11:22:33.123456Z",
  "captioned_filename": "clip_001_captioned_punchier_open.mp4",
  "clean_filename": "clip_001_clean_punchier_open.mp4",
  "transcript_filename": "clip_001_transcript_punchier_open.json",
  "caption_style_filename": "clip_001_caption_style_punchier_open.json",
  "timebase": "absolute",
  "boundaries": {
    "start_time": 15.0,
    "end_time": 48.0,
    "segments": [
      {"start": 15.0, "end": 22.0},
      {"start": 40.0, "end": 48.0}
    ]
  }
}
```

- `name` is what the user typed.
  It must be unique within the clip.
  It is also the identifier the read, activate and delete endpoints use, and the read and delete ones carry it in the URL path, so a name containing a character that does not survive a URL path - a slash above all - names a version that cannot be read back or deleted.
  Nothing rejects such a name when it is saved.
- The filename fields are bare names, not paths.
  Each names a file in the job's `clips` directory and, with `storage_keys.clip_export`, an object in storage.
- `captioned_filename` is `null` when the version was saved without burning captions, and `caption_style_filename` is `null` when the clip had no caption style of its own at the time.
- `timebase` records which timeline the versioned transcript uses.
  Versions written by the current backend always say `"absolute"`, meaning the word times are source-video times.
  Older entries have no `timebase` field at all; see "Reading a version" below for how those are handled.
- `boundaries` records where the clip sat in the source video when the version was saved.

**What `boundaries.segments` means.**
`start_time` and `end_time` are the hull of the clip: the earliest start and the latest end of everything it covers.
`segments` is the list of ranges the clip actually plays, in playback order.
For a single-range clip the two say the same thing and `segments` has one entry.
For a multi-segment clip they do not: the hull spans the gaps between segments, and the clip does not include them.
This is the same hull-versus-sum distinction the clip record itself makes, described in [ADR 0003](adr/0003-clip-records-its-artifact-name-and-segments.md).

`segments` is the field that makes restoring a version of a multi-segment clip possible.
The hull and the total length do not determine where the cuts fell, so without the segment list a restored story clip would come back as one long span containing the footage it deliberately dropped.

**The fallback for versions saved before `segments` existed.**
`boundaries.segments` was added later, so entries written before it have `boundaries` with only `start_time` and `end_time`, and older entries still have no `boundaries` at all.
The version data endpoint fills both gaps on read.
A missing `boundaries` block falls back to the clip's current `start_time` and `end_time`.
A `boundaries` block with no segments, or an empty list, reports its hull as a single segment spanning `start_time` to `end_time`.
So every read of a version returns a non-empty `segments` list and no consumer has to branch on whether the version predates the field.
For a clip that really was single-range the fallback is exact.
For a multi-segment clip saved before the field existed the gaps are genuinely lost, and the hull is the best answer available.

### Save a version - `POST /api/clips/{clip_id}/generate-captioned-edit`

**Request body:**
```json
{
  "version_name": "Punchier open",
  "burn_captions": true
}
```

**Validation:**
- `version_name` is required and must not be blank after trimming surrounding whitespace
- `version_name` must not match a version the clip already has, which is rejected with a 400 asking for a unique name
- `burn_captions` is optional and defaults to `true`; a non-boolean value is rejected with a 400
- The clip's uncaptioned video must be available, locally or in storage. That is the file the clip's render recorded, not a name worked out from the clip's shape - see [Re-encoding a clip needs to know which file holds its video](#re-encoding-a-clip-needs-to-know-which-file-holds-its-video). A clip that records no such file and is not a single range is refused with a 409
- A transcript for the clip must be available, either the clip's own edited one or the job's

**What it writes:**
The clean render is always produced, as a copy of the clip's uncaptioned video, so every version saved through this endpoint has a `clean_filename` and a `clean_url` backed by a real file.
That holds because the endpoint refuses to save at all when it cannot resolve that video; an `Original` adopted by the listing endpoint is weaker, as described there.
The captioned render is produced only when `burn_captions` is true, because burning captions is a full re-encode of the whole file.
When it is false, `captioned_filename` and `captioned_url` are both `null`, both in this response and wherever the version is read back.
Consumers must handle that null rather than building a URL out of a missing filename.

Captions are burned onto the cropped video, which starts at 0:00, so the word times are rebased onto the clip's own timeline for the burn.
The transcript saved with the version keeps absolute source times, which is what this endpoint always writes and what `"timebase": "absolute"` on the entry records.
Versions saved before that field existed are not all absolute, which is why reading one back is more involved than reading it as written; see "Reading a version whose timebase is unrecorded" below.

The version's caption style file is written only when the clip has a style of its own.
A clip falling back to the job's default style saves no style file, and `caption_style_filename` is `null`.

The new version is appended to the list and becomes the active version.

**Response:**
```json
{
  "ok": true,
  "version_name": "Punchier open",
  "captioned_filename": "clip_001_captioned_punchier_open.mp4",
  "clean_filename": "clip_001_clean_punchier_open.mp4",
  "captioned_url": "/api/clips/job-id/clip_001_captioned_punchier_open.mp4",
  "clean_url": "/api/clips/job-id/clip_001_clean_punchier_open.mp4"
}
```

Filenames are built from the version name with everything but letters, digits, underscores, spaces and dashes removed, spaces collapsed to underscores, lowercased, and cut to 50 characters.
That sanitised form only names files; the entry keeps the name as typed.
Uniqueness is checked on the typed name alone, so two different names that sanitise to the same string share the same filenames.
`Punchier open` and `punchier open` both sanitise to `punchier_open`, so saving the second overwrites the first version's files, and deleting either version deletes the files both entries name.

This endpoint is deliberately not routed through the Clip-rendering module - see [ADR 0002](adr/0002-captioned-edit-stays-out-of-renderer.md).
The `burn_captions` behaviour is pinned by `backend/tests/test_burn_captions_flag.py`.

### List versions - `GET /api/clips/{clip_id}/versions`

**Response:**
```json
{
  "versions": [ ... ],
  "active_version": "Punchier open"
}
```

`versions` holds the entries exactly as stored, in the order they were saved, oldest first.

**Adopting a clip's first render as "Original".**
A clip generated by the pipeline has a captioned video but no version history, because nobody saved one.
When this endpoint finds no versions and the clip's original `{artifact_name}_captioned.mp4` exists, it adopts that render as a version named `Original` before answering, so the editor has something to compare later versions against.
That entry points at the existing captioned file, gets a clean copy of the cropped video when that video is still on hand, and gets a transcript file written from the clip's edited transcript when it has one and from the job transcript otherwise.
Its `created_at` is built from the captioned file's modification time read in the server's local timezone and then labelled `Z`, falling back to now if that cannot be read.
A version saved through the save endpoint uses UTC, so the two timestamps are not on the same clock, and an adopted `Original` can sort after a version that was saved later.
It is marked `"timebase": "absolute"` and carries the clip's current boundaries and segments.
It becomes the active version.
The adoption happens once: the next call sees a non-empty list and does nothing.

Two things about an adopted `Original` are worth knowing before relying on it.

Its `clean_filename` is `null` when no clean copy was made.
That happens for a clip that records no uncaptioned video of its own, which is any multi-segment clip rendered before that file was recorded, and it means the version has a captioned render but nothing to show without captions.
The entry never names a file nobody wrote, so a consumer can trust the name it is given - but it does have to handle the `null`, the same way it already handles a `null` `captioned_filename` from a version saved with `burn_captions` false.

Its `captioned_filename` is the clip's canonical render, `{artifact_name}_captioned.mp4`, not a copy made for the version.
Deleting the `Original` version therefore deletes the clip's own captioned render, because delete removes every file the entry names.
Once that file is gone the clip cannot be adopted again either, since adoption is what its presence triggers.

### Read a version - `GET /api/clips/{clip_id}/version/{version_name}`

Returns what the editor needs to restore a version: its words, its caption style and its boundaries.
An unknown version name is a 404.

**Response:**
```json
{
  "version_name": "Punchier open",
  "words": [{"text": "Hello", "start": 15.2, "end": 15.5}],
  "caption_style": {"font_size": 48},
  "boundaries": {
    "start_time": 15.0,
    "end_time": 48.0,
    "segments": [{"start": 15.0, "end": 22.0}, {"start": 40.0, "end": 48.0}]
  },
  "created_at": "2026-05-04T11:22:33.123456Z"
}
```

`words` is empty when the version's transcript file cannot be found, and `caption_style` is `null` when the version has no style file.
`boundaries` is always complete, with the fallbacks described above filled in.

**Reading a version whose timebase is unrecorded.**
A version marked `"timebase": "absolute"` is returned unchanged, so its word times are absolute source times.
Versions written before the `timebase` field existed are not consistent: an edited version stored clip-relative times, while an adopted `Original` stored absolute ones, and nothing on disk distinguishes them.
The endpoint works out which reading is right rather than guessing.
Both readings were produced by keeping only the words inside the clip, so it first asks which of the two - the times as written, or the times shifted forward by the clip's start - lands inside the clip's hull, with a one-second tolerance at each edge.
The test is against the hull, `start_time` to `end_time`, not against the individual segments, so for a multi-segment clip a word sitting in a gap still counts as fitting.
When exactly one fits, that is the answer.
When both fit, which happens for a clip late enough in the video that the unshifted times also land inside it, it compares each reading against the word start times in the job transcript and takes the one that lines up with more real words.
A tie keeps the times as written, and that includes the common case where neither reading matches any job-transcript word start at all.
Editing only ever changed word text, never timings, so the matching reading is the correct one.
When neither reading fits, the file is returned as written.
The job transcript is not consulted in that case: the tie-break only runs when both readings fit, so a neither-fits version is left alone whether or not a transcript exists.
The times also stay as written when the tie-break has nothing to work with, meaning the job transcript is missing or empty.
Those two are the gap in the guarantee: an unmarked version can come back exactly as stored, so a caller cannot assume every response is absolute.
The response carries no timebase marker of its own, so there is nothing in it that says which case applied.

### Choose the active version - `POST /api/clips/{clip_id}/active-version`

Takes `{"version_name": "..."}` and records which version the editor previews.
The name is required, and a name that is not in the list is a 404.
Responds with `{"ok": true, "active_version": "..."}`.

### Delete a version - `DELETE /api/clips/{clip_id}/version/{version_name}`

Removes the entry and every file it named, locally and in storage.
An unknown version name is a 404.
When the deleted version was the active one, the most recently saved of the remaining versions becomes active, or `active_version` becomes `null` when none are left.

**Response:**
```json
{
  "ok": true,
  "deleted_version": "Punchier open",
  "active_version": "Original",
  "versions_remaining": 1
}
```

## Files Modified

- `backend/app/routes/clips.py` - Enhanced trim, added split, source-video, and frame endpoints
- `backend/tests/test_clip_editing.py` - 29 comprehensive tests

## Tests

```bash
cd backend
uv run pytest tests/test_clip_editing.py -v
```

29 tests covering:
- Metadata updates (3 tests)
- Enhanced trim with full re-processing (8 tests)
- Split with validation and new clip creation (8 tests)
- Source video serving with R2 fallback (5 tests)
- Frame extraction (5 tests)

The multi-segment trim shape is covered separately in `backend/tests/test_clip_trim_segments.py`.
