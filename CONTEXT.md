# Context

The words this codebase uses for the things it deals with, and what they are agreed to mean.

This file grows as decisions land, so it does not cover the whole product.
It covers the terms that have actually been settled - today, the ones about which video a job is about and what may be reused between two jobs about the same one.
The reasoning behind each is in `docs/adr/`; this is the vocabulary, not the argument.

## Which video is this

**Source key** - a short string naming the *video* a job is about, as opposed to how the job was submitted.
`youtube:{video_id}` for a link, `sha256:{hex}` for an uploaded file.
Two jobs carrying the same source key are about the same video.
Minted in `services/source_cache.py`; recorded on `JobRecord.source_key`.

**Unknown video** - a job whose source is one we have no way to identify, stored as a `NULL` source key.
Not a failure and not an error state.
A job with no key takes part in nothing that is keyed on the video, and otherwise runs exactly like any other job.
Every job created before source keys existed is one of these, and there is no backfill.

Avoid "video id" for a source key: a YouTube id is one, a digest is not.
Avoid "cache key" too - what a source key names is an identity, and several different stores are keyed on it.

Note that `routes/clips.py` uses `source_key` as a local variable for an *object storage key*.
That is a different concept that happens to share a name.

## Source video

**Job source** - the video a job runs on, at `data_dir/jobs/{job_id}/source.mp4` and stored under the job's own prefix.
Every stage after the download reads this file and no other, so a job always owns its source outright rather than pointing at somebody else's.

A run gets one in this order, and stops at the first it finds.

1. **This job's own stored source.** What makes a retry of a job cost nothing here.
2. **A production of the same video already in flight** - another run downloading it right now, whose file this run copies when it lands. A/B test legs and a batch repeating a link are minted together and started in the same instant, so step 1 misses for all of them; without this they each pull the same several hundred megabytes across the internet, over one link, at once.
3. **The internet**, via `yt-dlp`.

Sharing what a download fetched is safe by what can reach it: only a job whose source is a URL downloads anything, and the only URLs this app mints a key for are YouTube links, whose content is public.
A job with an **unknown video** neither joins a download nor lets one join its own.

There is deliberately no *stored* counterpart - no shared copy of a video that a later job could take.
Reuse across time is what a stored transcript is for, and it is worth having because a transcript is small and expensive; a source video is the opposite, and a shared copy would raise questions about lifetime and eviction that nothing yet needs answered.

## Transcripts

**Job transcript** - the transcript belonging to one job, at `data_dir/jobs/{job_id}/transcript.json`.
This is the one every endpoint serves, translates and captions from, and the one a user may correct through the update endpoint.
Corrections are a property of that job.

**Stored transcript** - a transcript filed against a *video* so that any later job about the same video can reuse it, in the `transcripts` table with its JSON in storage.
Always raw, unmodified Whisper output for one model.
Never holds a user's corrections, in either direction.

Say "stored transcript", not "cached transcript", when the distinction from a job transcript matters.
The store is a cache in the sense that losing it costs only time, but the word invites the assumption that anything can be written into it, and the invariant above is the whole reason it is safe to share.

**Model size** - the Whisper model a transcript was produced by, from `WHISPER_MODEL_SIZE`.
Part of a stored transcript's identity, so changing it retires every entry without anything having to be deleted.

**Scope** - who may reuse a stored transcript: `global`, `tenant:{tenant_id}`, or `user:{user_id}`.
Decided in `tenant_scope.py`, alongside the visibility rules for jobs, clips and projects.

**Production** - one run's making of something, while it is still happening.
At most one run at a time produces a given thing; every other run that wants it waits on that one result instead of making its own.
A production is in memory and lasts only as long as the run: what is *stored* is what survives it.
The word for the two together is *reuse*, and they answer the same question a beat apart - "has anyone already done this" and "is anyone doing it right now".

Two things are produced this way, and they are the two slow steps of a run: the **transcription** of a video, keyed by video, model and scope, and the **download** of a video, keyed by video alone (see [Source video](#source-video)).
The machinery is `services/single_flight.py`, which is deliberately about neither: the claim being made with no `await` between the look and the claim, and the wait being shielded so a cancelled waiter does not cancel the run everyone else is waiting on, are the sort of thing two copies end up disagreeing about.

## Reuse rules

A run looks for a transcript in this order, and stops at the first one it finds.

1. **This job's own transcript.** First, because it is the only one that can carry corrections a user made.
2. **A stored transcript of the same video by the same model**, if the run is allowed to see it. Copied into the job so that everything downstream cannot tell it from a fresh one.
3. **A production of that same video already in flight.** Step 2 is only true of the instant it was asked, and a batch and an A/B test ask it from every one of their jobs at once - so they all miss together, and without this they would all queue for the one GPU and transcribe identical audio in turn. A run waiting on a production is *not* in the GPU queue, so unrelated jobs are not stuck behind it either.
4. **Whisper.** The result is written to the job and filed as a stored transcript in the same breath, before the run goes any further, and handed to anyone waiting on the production.

Who may see what:

- A **YouTube** video's transcript is filed `global` and reused by anyone. The content is public, so an entry says nothing the requester could not have fetched themselves.
- An **upload's** transcript is filed under the job's owner - its tenant, or the person who made it when there is no tenant. A hit needs byte-identical files, so the requester already holds the content; all a wider entry could tell them is that somebody else had it first.
- A job with an **unknown video** neither reads nor writes one.

A production is scoped the same way an entry is, so two tenants who uploaded the same file never wait on each other: sharing a production is only safe where either could have read the other's stored entry.

Reuse is an optimisation and is allowed to fail.
An entry whose transcript has gone missing or will not parse is deleted, and the run transcribes.
A production that ends without a transcript - its run failed, or was cancelled - releases everyone waiting on it to transcribe for themselves, and a run cancelled while waiting does not take the production down with it.
Nothing about reuse ever fails a job.

**Forced transcription** - `JobRecord.force_transcribe`, the escape hatch for a transcript that is wrong in a way nothing can detect: a truncated download reported as a success, the wrong audio track, a video whose audio was replaced upstream.
A forced run skips all three reuse steps, its own job transcript included, and the transcript it produces replaces the stored entry rather than sitting beside it.
It neither joins another run's production nor lets one join its own, for the same reason: being asked to ignore every transcript already about this video means every one.
Any approved user may ask for it, because a stored transcript holds nothing but raw Whisper output at one model size, so anyone re-transcribing the same video at the same model produces an equally valid entry.
A YouTube entry is filed `global`, so forcing one rewrites the entry every tenant reuses - deliberately, since a wrong shared entry is exactly what the escape hatch exists to repair, and the same reasoning says the replacement is as legitimate as what it displaces.
An equally valid entry is not necessarily an equally *good* one, so every replacement is logged with who asked for it.
It is asked for when a job is created or retried with a new prompt, and it stays on the job, so running that job again forces again - including a plain retry, which re-runs the same job and would overwrite corrections made to its transcript.
That is why the job page says a job transcribes from scratch, next to the retry button rather than buried in the run's messages.
Changing `WHISPER_MODEL_SIZE` remains the way to retire *every* entry; there is no purge endpoint and none is wanted.

See `docs/adr/0005-a-source-key-names-the-video-behind-a-job.md` and
`docs/adr/0006-a-transcript-is-stored-per-video-model-and-audience.md`.

## A clip's files

**The clip's own renders** - the files a render of a clip writes, under the clip's artifact name and nothing else.
The **edit base** (`{name}_cropped.mp4`) is the whole clip with no captions and no decoration, and is what every later re-encode starts from.
The **body** (`{name}_captioned.mp4`) is that with captions burned in and nothing else, and is what a compilation stitches.
The **preview** is the finished clip - body plus music and intro/outro - and is what `preview_url` points at.
It is a file of its own (`{name}_preview.mp4`) only for a clip that has music or an intro or an outro, because only then is the finished clip a different video from the body; a clip with none of those - which is every clip unless somebody asked for one - *is* its body, and its `preview_url` names the body rather than a copy of it.
The **poster** (`{name}_poster.jpg`) is one still cut out of the edit base - the picture a clip card shows before anybody presses play.
It comes off the edit base rather than off the finished clip because a card opens on the clip's clean view, and a still carrying captions or an intro card over a video that plays neither is a picture of a different clip.
It is the one render that is allowed to be missing: a clip whose poster would not cut is still a clip.
A clip rendered before posters existed has none either, and rather than let that card go on loading the whole video for its first frame, `GET /api/clips/{clip_id}/poster` cuts one on the first ask and records it - the same still off the same file, just taken later.
A re-render replaces all of these.

**Working files** - what a render writes on its way to those: the per-segment crops and caption burns (`{name}_seg00_cropped.mp4` and friends), the stitch of them (`{name}_merged.mp4`), the music mix (`{name}_mixed.mp4`), the overlaid copy (`{name}_overlaid.mp4`) and the ASS subtitle scripts the caption burns are driven by.
Each is read once by the step after it and dead the moment it has been.
None is uploaded, named by any record or reachable from any route, so a render clears them when it finishes as well as before it starts - measured on a three-segment story clip with a music bed, a finished render used to leave 24.76 MB beside the 25.06 MB it meant to keep.
Where a working file's bytes *are* one of the clip's own files - the stitch is the body, and whatever decorated the clip last is the preview - the clip's file is that working file renamed rather than copied, so the finished video is written once rather than twice.

**A version** - a saved alternative rendering of the same clip, listed in `{name}_versions.json`.
Everything a version writes carries that version's name, so a version's files are its own and go when it goes.

**Original** is the one version nobody saved: it is minted the first time anyone asks a clip for its versions, and it *names* the clip's own renders rather than snapshotting them - "the clip as it stands" is what the clip's own files already are.
That is why removing a version leaves the clip's own renders alone: a version may reference them, but taking them would leave a clip with nothing to play and nothing to re-caption.
