# ADR 0005 - a source key names the video behind a job

## Status

Accepted. Amended by [ADR 0008](0008-an-upload-arrives-in-chunks.md), which moves *where* an upload's digest is computed - now once, when its chunks are assembled - and leaves the key itself unchanged.

## Context

A job knows how it was submitted - a URL or an uploaded file - but not *which video* it is about.
Those are different questions, and only the second one is useful for avoiding repeated work.

Nothing in the system can currently answer "have we already done this for this video".
Transcription, the most expensive step and the one contending for a single shared GPU, is skipped only when the *same job id* runs again.
Submitting the same link twice, retrying with a different prompt, running a batch, or setting up an A/B test all mint new job ids and transcribe identical audio from scratch.
The same is true of the source video itself: each of those downloads and stores its own copy.

Both of those fixes need one agreed answer to "is this the same video", and neither can be built until a job records it.

## Decision

Every job records a `source_key`: a short string naming the video, in one of two forms.

**A YouTube link is keyed on its video id: `youtube:{video_id}`.**
The id is the only part of a link that says which video it is.
Everything else says how the link was copied: a `t=` timestamp, a `list=` playlist, YouTube's own `si=` share tracking, `www` or `m` or `music`, `youtu.be` instead of `youtube.com`, `/shorts/` or `/embed/` or `/live/` instead of `/watch`.
All of those normalize away, so every way of writing a link to one video produces one key.
The id itself is taken exactly as written, because YouTube ids are case sensitive and lowercasing them would merge unrelated videos.

**An uploaded file is keyed on its bytes: `sha256:{hex}`.**
An upload has no name of its own that means anything - two people can upload the same recording under different filenames, and one person can upload two different recordings under the same one.
The content is the only honest identity it has.
The digest is computed inside the streaming loop that already writes the upload to disk in 1 MB chunks, so hashing rides along on bytes that are in hand.
Hashing it later would mean reading multi-gigabyte files back off disk on every run and every retry, which would cost more than the work being saved.

**A source we cannot identify has no key.**
A link on a host we have no id scheme for gets `NULL` rather than a borrowed `youtube:` key, because a made-up key is worse than no key: it lets two unrelated videos collide on one identity.
The same applies to a YouTube link whose id position holds something that is not an id - a video id is exactly eleven URL-safe base64 characters, and anything else is not one, however the link was written.
That also keeps the key inside the column that stores it, so a long string in a link cannot turn job creation into a database error.

**A key becomes a path by splitting on the colon: `youtube/{id}` and `sha256/{hex}`.**
The stored key keeps its colon - the column format does not change - but `source_key_path` is the one place that says how a key becomes somewhere to put something.
Anything stored per video needs that: the shared copy of the source video, and a cached transcript, each as a local file path and as an object key.
Two reasons to decide it here rather than leave it to whoever needs it first.
The small one is that a colon is percent-encoded in URLs and is an illegal filename character on Windows and SMB shares, so it cannot appear in a path that has to work everywhere.
The larger one is that a transcript cache and a shared video store are separate pieces of work that will not consult each other, and two independently invented layouts for one identity is how the same video ends up filed under two names.
Only keys this module minted may become paths: the kind must be one of the two and the value must be plain URL-safe characters, so a "key" carrying `..` or a slash raises rather than writing outside the directory it named.
`NULL` is not a key and never becomes a path either; passing it raises the same refusal, so a caller that forgot the "unknown video" case hears about it there rather than in a crash further along.

Two limits on the layout, written down here because whoever builds on it will otherwise assume they are not there.

The first is case.
The id keeps its case, so two ids differing only in case are two paths - but only on a store that tells upper and lower case apart.
That holds for the places these paths are used, a Linux data directory and an S3-compatible bucket, and it does not hold on Windows, SMB, or a default macOS filesystem, where those two videos would land on one path.
Anything that mirrors this layout onto such a store has to encode the id first.

The second is tenancy.
The path names the video and nothing else, so anything filed under it is shared by every tenant, and two tenants uploading byte-identical files land on one path by construction.
That is deliberate for what the key is for - a transcript of a video is the same transcript whoever asked for it - but it is a decision about *stored bytes*, and this ADR does not make it.
Whoever first stores something per video decides whether that store may be global, and if it may not, scopes it above this path rather than inside it.
Today nothing reads by key at all: a job only records one.

**Jobs created before this column existed read as `NULL`, and there is no backfill.**
`NULL` means "unknown video", and its rule is simple enough that nothing downstream needs to branch on it: a job with no key takes part in nothing keyed on the video, and otherwise runs exactly like any other job.
A backfill could only guess, and guessing wrong here means one job silently reusing another job's video.

**Retrying with a new prompt inherits the original job's key rather than recomputing it.**
A retry is a fresh run over the same video, so it is about the same video by definition.
Inheriting also matters for uploads, where the bytes are the only evidence and re-reading them is exactly what we refuse to do.
A job predating the column has nothing to inherit; when its source is a link, the key is read from the URL, so old jobs pick one up on their next retry.

## Consequences

- `JobRecord.source_key` is nullable and indexed, because the question asked of it is "which other jobs share this key", asked across the whole table.
- Every path that creates a job record sets it: plain creation from a link or an upload, retry-with-prompt, batch creation, and A/B test creation.
  Each has a test, because a path that forgets produces a job that quietly takes part in nothing, with no error to notice.
  Plain retry is not one of them: it re-runs the same job id in place, so there is no new record and nothing to propagate.
  The clip-merge endpoint in `routes/clips.py` is not one of them either, and deliberately so: a merge job stitches clips from several jobs together, so there is no single video it is about, and `NULL` says exactly that.
- Identity lives in `backend/app/services/source_cache.py`, which is where the reuse rules built on top of it will go.
- `source_key_path` is the only sanctioned way to turn a key into a path component, so `storage_keys` builders and any local-disk layout compose it rather than splitting the key themselves.
- Two YouTube jobs share a key if and only if they name the same video id.
  Two uploads share a key if and only if their files are byte identical - a re-encode, a trim, or a different container is a different video as far as this is concerned, which is the conservative direction: it costs a cache miss, never a wrong hit.
- A YouTube job and an upload of that same video do not share a key.
  Recognising that would mean fetching and hashing the YouTube video before knowing whether it was worth it.
- `routes/clips.py` uses `source_key` as a local variable name for an *object storage key*.
  That is a different concept that happens to share a name; the two must not be conflated.
