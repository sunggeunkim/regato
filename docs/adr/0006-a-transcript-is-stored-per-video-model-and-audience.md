# ADR 0006 - a transcript is stored per video, model and audience

## Status

Accepted

## Context

Transcription is the most expensive thing this product does and the only thing contending for a single shared GPU.
Until now it was skipped in exactly one case: the *same job id* running again over a transcript still sitting in its own directory.

Every other way of arriving at the same audio paid full price.
Submitting a link a second time, retrying with a different prompt, running a batch, and setting up an A/B test all mint new job ids, and each one ran Whisper again over bytes we had already transcribed.

ADR 0005 gave a job a `source_key` so that two jobs about one video can be recognised as such, and deliberately stopped there: it says a key can become a path, and leaves it to whoever first stores something per video to decide who may read it.
This is that decision.

## Decision

**A stored transcript is identified by `(source_key, model_size, scope)` and by nothing else.**

`source_key` is what makes it about a video rather than about a job.
`model_size` is in the identity so that changing `WHISPER_MODEL_SIZE` invalidates every entry without a purge step: old rows simply go cold and new ones are written beside them.

`device` and `compute_type` are deliberately **not** in the identity.
They are deployment accidents, and one of them changes by itself: when the GPU is unavailable the runtime falls back to CPU.
Keying on that would fork the store into a parallel universe on the first outage and silently double the transcription bill afterwards, for entries that are identical in content.
They are recorded on the row as metadata instead, and what is recorded is what actually ran - `transcriber.active_runtime()` reports the fallback as a fallback, because a field that says "cuda" during a GPU outage is worse than no field at all.

**A YouTube video is filed globally; an upload is filed under its owner.**

This asymmetry is the part a future reader is most likely to second-guess, so here is the whole of it.

A YouTube entry leaks nothing.
The content is public, so an entry says nothing the requester could not have fetched for themselves, and sharing across tenants is where nearly all the reuse lives - the same link submitted twice, by anybody, is the ordinary case.

An upload entry is different only in what a hit would reveal.
Reusing one takes byte-identical files, so a hit means the requester already holds the content and learns nothing about it.
What they would learn is that somebody *else* had it first.
That is a real leak, and the benefit bought with it is close to zero, because two unconnected people holding the same bytes is rare.
Not a trade worth making.

"Its owner" is the job's visibility domain and nothing wider: the tenant, when the job lives in a tenant's project, and otherwise the person who created it.
Those are the two audiences a job can have, so they are the two an entry filed on its behalf can have.
A tenant-less job filed under `global` would hand every user every other user's uploads; filed under nothing at all it would get no reuse from retries and batches, which is most of the value for uploads.

The rule lives in `tenant_scope.py` next to the rules for jobs, clips and projects, because a second home for tenant visibility is how two of them end up disagreeing.
Reading uses a predicate over the scopes a requester may see, not equality with the scope they would write.
Those give the same answer today - each kind of key is only ever written under one scope - but the predicate is the actual rule, so a mis-filed row cannot be read across a tenant boundary.

**The row is the index; the transcript itself is a file.**

Word-level timestamps run to megabytes per video and would make database backups much worse for no gain.
The row records `storage_key` rather than recomputing it, so a later change to the path layout cannot strand the entries written under the old one.

The canonical bytes are a real file under the data directory, and the object store holds a copy.
That way round is load-bearing.
In local mode the storage backend is a no-op, so a design that asked the backend whether an object existed would answer "no" forever there - which is most deployments, and would have made this feature look like it worked while doing nothing.

The object is written before the row.
A crash between the two then leaves an orphaned object, which reads as a clean miss.
The opposite order leaves a row promising a transcript that is not there.

**The path is `transcripts/{scope}/{source_key}/{model}.json`, with the scope outside the video.**

ADR 0005 said the video path names the video and nothing else, so two tenants uploading byte-identical files land on one path by construction.
A shared directory for a private upload would hand one of them the other's transcript, so the audience has to be the outer directory.
Each part is built by whoever owns that vocabulary - `source_key_path` for the video, `tenant_scope.scope_path` for the audience - so the layout composes settled translations instead of re-deriving them.

**An entry always holds raw, unmodified Whisper output for that model.**

That one sentence is what makes an entry safe to share, cheap to invalidate and reproducible.
It is why a job's own transcript is tried *first*: a user can correct a transcript through the update endpoint, and those corrections are a property of that job, not of the video.
Reading a shared entry over them would throw them away, and writing them into one would quietly rewrite what every other job about that video sees.

Per-video saved corrections are a plausible feature.
They are a different feature wearing this one's clothes, and building them here would cost this store the property that makes it safe.

**An entry is filed the moment the transcribe stage succeeds, not at the end of the run.**

The transcript is valid whether or not a later stage failed or the user cancelled - and a cancel part-way through a run is exactly when the expensive work is most worth keeping.

**A zero-segment transcript is stored like any other.**

A silent or music-only video is a legitimate and expensive result.
Refusing to store it means paying full GPU cost for that video forever.
`segment_count` on the row is what makes the suspicious ones findable later with one query rather than by reading every object.

**A broken entry degrades; it never raises.**

If a row exists but its object is missing or will not parse, the row is deleted with a warning and the job transcribes as if there had been no entry.
A row is a claim that a transcript exists; when the claim is false, leaving it sends every later job about that video down the same dead end.
More broadly: nothing in `transcript_cache` raises.
A cache is an optimisation, and a broken one degrades to the uncached path, which is slow but correct.

**Two runs racing to file the same video resolve to one row, portably.**

The unique constraint on `(source_key, model_size, scope)` is what tells them apart, and the loser accepts the winner's row.
Two jobs transcribing one video at once is wasteful, not wrong - both transcripts are of the same video by the same model - and removing the waste is separate work that this deliberately does not attempt.

The conflict is caught as an integrity error and absorbed, rather than expressed as Postgres's `ON CONFLICT`.
Production runs Postgres but the test suite runs SQLite in memory, and a Postgres-only construct would make this the one path the tests could not cover.

## Consequences

- `TranscriptRecord` carries `UNIQUE (source_key, model_size, scope)`, and the table is created by the startup `create_all` like every other table.
- `transcript_repository.py` follows the repository convention - flush, never commit - which matters more than usual here, because the caller is also who has to unwind the transaction after a conflict.
- `last_used_at` moves on every hit, in a transaction of its own after the hit has been decided, so that a database hiccup while recording it costs a timestamp rather than a run of the GPU. Nothing evicts anything: transcript JSON is negligible beside the source videos and exported clips already in the bucket, and when retention does come up it can be decided from what was actually reused rather than from a guess.
- The whole thing rests on a claim made elsewhere: that the bytes transcribed are of the video the key names. They were not, for one common kind of link. `source_key_for_url` reads the id out of `v=` and normalises the `list=` away, but yt-dlp reads the same link as a request for the *playlist* and fetches its first video, and YouTube hands out `list=WL` and `list=RD…` links by itself. That was already a job about the wrong video before any of this. Filing its transcript under the right video's global key would have turned one pasted link into a wrong transcript that every later job about that video reused, and that nothing repaired - a correct run would find the poisoned entry and never transcribe at all. `downloader.download_video` and `get_video_metadata` now pass `noplaylist`, so the downloader and the source key agree on which video a link names.
- A job with no `source_key` neither reads nor writes an entry and otherwise runs exactly as before. That includes every job made before ADR 0005.
- After a genuine race the object at a key holds the losing run's transcript while the row describes the winner's. Both are raw output of the same model over the same audio, so the two can differ by a segment. It is cosmetic, it needs two runs to collide on one video, and the alternatives - skipping the write, or reaching into another transaction's row - are each worse than the drift.
- The job page distinguishes the three outcomes in its transcribe message: this job's own transcript, this video's transcript from an earlier job, or a fresh transcription.
- `WHISPER_MODEL_SIZE` becomes a path component. A value that is not one - a local model directory, say - disables the store with a warning rather than writing somewhere nobody meant.
