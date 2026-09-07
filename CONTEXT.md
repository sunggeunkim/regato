# Context

The words this codebase uses for the things it deals with, and what they are agreed to mean.

This file grows as decisions land, so it does not cover the whole product.
It covers the terms that have actually been settled - today, the ones about which video a job is about, what may be reused between two jobs about the same one, and which model reads a transcript to pick the clips.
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

## Uploading a video

**Upload session** - a video on its way to the server, before any job exists for it, identified by an `upload_id`.
Its bytes accumulate in one staged file at `data_dir/uploads/{upload_id}.part`.
It belongs to the person who began it and to nobody else; it becomes shared when it becomes a job.
A whole video cannot be sent in one request over the public site - Cloudflare refuses a body over 100 MB at its own edge - so this is how every upload arrives.

**Received offset** - how much of an upload session has landed.
There is exactly one copy of this number and it is the size of the staged file.
Nothing mirrors it in a column, so nothing can disagree with the bytes.

**Claiming an upload** - turning a finished session into a job: the row is removed, the bytes are hashed into a source key, and the file is renamed into the job's directory.
An upload can be claimed once.
Say "claim", not "finalize" or "commit", when the distinction from merely finishing the transfer matters: the bytes can all be there without a job existing, and a job creation that is refused leaves them exactly as they were, still resumable.

**Abandoned upload** - a session nothing has added to for 24 hours.
Swept at startup, with its bytes.
Not an error and not reported to anybody.

The source key of an upload is minted at claim time rather than while the bytes stream past, because a digest cannot cross an HTTP request; see [ADR 0008](docs/adr/0008-an-upload-arrives-in-chunks.md).
The key itself is unchanged - the same recording split any two ways is one video.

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

## Reuse rules

A run looks for a transcript in this order, and stops at the first one it finds.

1. **This job's own transcript.** First, because it is the only one that can carry corrections a user made.
2. **A stored transcript of the same video by the same model**, if the run is allowed to see it. Copied into the job so that everything downstream cannot tell it from a fresh one.
3. **Whisper.** The result is written to the job and filed as a stored transcript in the same breath, before the run goes any further.

Who may see what:

- A **YouTube** video's transcript is filed `global` and reused by anyone. The content is public, so an entry says nothing the requester could not have fetched themselves.
- An **upload's** transcript is filed under the job's owner - its tenant, or the person who made it when there is no tenant. A hit needs byte-identical files, so the requester already holds the content; all a wider entry could tell them is that somebody else had it first.
- A job with an **unknown video** neither reads nor writes one.

Reuse is an optimisation and is allowed to fail.
An entry whose transcript has gone missing or will not parse is deleted, and the run transcribes.
Nothing about reuse ever fails a job.

**Forced transcription** - `JobRecord.force_transcribe`, the escape hatch for a transcript that is wrong in a way nothing can detect: a truncated download reported as a success, the wrong audio track, a video whose audio was replaced upstream.
A forced run skips both reuse steps, its own job transcript included, and the transcript it produces replaces the stored entry rather than sitting beside it.
Any approved user may ask for it, because a stored transcript holds nothing but raw Whisper output at one model size, so anyone re-transcribing the same video at the same model produces an equally valid entry.
A YouTube entry is filed `global`, so forcing one rewrites the entry every tenant reuses - deliberately, since a wrong shared entry is exactly what the escape hatch exists to repair, and the same reasoning says the replacement is as legitimate as what it displaces.
An equally valid entry is not necessarily an equally *good* one, so every replacement is logged with who asked for it.
It is asked for when a job is created or retried with a new prompt, and it stays on the job, so running that job again forces again - including a plain retry, which re-runs the same job and would overwrite corrections made to its transcript.
That is why the job page says a job transcribes from scratch, next to the retry button rather than buried in the run's messages.
Changing `WHISPER_MODEL_SIZE` remains the way to retire *every* entry; there is no purge endpoint and none is wanted.

See `docs/adr/0005-a-source-key-names-the-video-behind-a-job.md` and
`docs/adr/0006-a-transcript-is-stored-per-video-model-and-audience.md`.

## Analysing a transcript

**Analysis model** - the OpenAI model that reads a transcript and picks the segments that become clips.
Chosen per job and recorded on `JobRecord.analysis_model`; the one home for what it means is `analysis_model.py`.

Never call it just "the model".
This pipeline runs two, one per stage, and the other already has a name: the **model size** above is the Whisper model that produced the transcript.
Avoid "LLM" and "AI model" too, which name the vendor's category rather than the job this one does here.

**Catalogue** - the analysis models this app will run, held in code rather than in the database, because a model only becomes offerable once someone has checked it answers in the shape the pipeline parses.
One entry is the default, and it is the catalogue that says which.

**Retired model** - one taken out of the catalogue, usually because OpenAI switched it off.
A job that recorded a retired model keeps saying so, because that is what analysed it.
It simply cannot be chosen again, and a plain retry of such a job is refused rather than quietly run on something else.

**Unset analysis model** - a `NULL` column, meaning a job made before the choice existed.
Such a job runs on `OPENAI_MODEL`, which is what it really ran on.
Every job created since is written with a real name by `create_job`, so `NULL` never comes to mean anything else.
A job in a mode that analyses nothing is not one of these: manual mode defines its own segments, and a clip-merge job stitches finished clips together, so neither ever asks a model anything.
For those the question has no answer rather than a default one, and the mode is what tells them apart from a job that predates the choice.
`analysis_model.ANALYSING_MODES` is the list, and it names what a mode *does* rather than excluding manual by name, so a mode added later records nothing until somebody says it should.

## Caption language

**Caption language** - the language of the burned-in on-screen text for a job, recorded on `JobRecord.caption_language` as an ISO 639-1 code.
English (`en`) and Korean (`ko`) are offered; Korean is the default.
The one home for what it means is `caption_language.py`.

It is a rendering choice, not a transcription choice.
The **job transcript** stays in the spoken language Whisper produced, because that is what analysis, corrections and reuse read.
When every spoken segment is already in the caption language, captions burn from it.
When any segment is not, a translation is derived and only that is handed to the captioner.
Whisper's language tag is not this question: it is one label for the whole video, and a Korean greeting plus an English sermon still comes back tagged `ko`.

_Avoid_: translation language, Whisper language, spoken language — those name other things.
An empty column is a job made before the choice existed, which captions from the transcript, the way those jobs actually ran.
Every job created since is written with a real code by `create_job`, so `NULL` never comes to mean the default.
