# ADR 0009 - the analysis model is chosen per job

## Status

Accepted.

## Context

Three things in this app call OpenAI, and one of them decides what the product produces.
`analyzer.py` reads a transcript and picks the segments that become clips.
`translator.py` and `caption_generator.py` do smaller, later jobs on clips that already exist.

All three read one setting, `OPENAI_MODEL`, and nobody using the app can see it or change it.
That setting is the single largest lever over what comes out of a run: a cheap model and an expensive one, given the same transcript and the same prompt, return different clips.
A user can already change the prompt, the clip durations, the platforms, the captions and the music, and can compare two prompts side by side in an A/B test.
The one input they cannot touch is the one most likely to explain why a run was disappointing.

There is a second problem underneath.
`OPENAI_MODEL` is a deployment setting, so a job's record does not say what analysed it.
Change the setting and every past job silently starts claiming a history it does not have, because it never claimed anything at all.

## Decision

**A job records its own analysis model, on `JobRecord.analysis_model`.**

Not on `PromptVersion`, which is where the rest of the analysis recipe lives.
A prompt version is only created when a custom system prompt is submitted, and its `project_id` is not nullable while a job's is, so a job run on the default prompt or outside a project has none at all.
That is the ordinary case, and a setting every AI run needs cannot live somewhere most runs do not reach.
Prompt versions are also deduplicated by exact match on their fields, so a model stored there would either have to join that key or let two runs on different models collapse into one version, which would make the A/B page claim two jobs were configured identically when they were not.

The precedent is `force_transcribe`, which sits on the job for the same reason and says so in its own comment: it belongs in the record, and re-running the job should repeat it.

**One module, `app/analysis_model.py`, owns everything about it.**

Four rules travel with this feature: which models may be offered, which one is the default, what a job actually runs on, and what an empty column means.
Spread across the callers that need them, that is four rules copied into eight places - job creation, plain retry, retry with a new prompt, template save, `create_job`, the pipeline, the list endpoint and the form.
Each rule is one line, which is exactly what makes copying it cheap and getting it subtly wrong cheaper.

`tenant_scope.py` exists for the same reason and records it plainly: a second home for tenant visibility is how two of them end up disagreeing.
This module sits beside it at the top level of `app/` rather than under `services/`, because `services/` holds things that wrap a pipeline stage or a store, and this wraps neither.
It does no I/O at all.

**It answers two questions, and only one of them can refuse.**

Asking what a job runs on is a question of fact and never fails.
A job in a mode that analyses nothing answers nothing, because the question has no answer for it rather than a default one.
Those modes are named as a set rather than by excluding manual, because manual is not the only one: a clip-merge job stitches finished clips together and never reaches the analyze stage either.
Keying on what a mode does means a mode added later records nothing until somebody says it should, which is the safe direction - a mode wrongly given a model claims on its own page to have been analysed.
A job with a model answers that model, even one since retired, because that is what analysed it.
An empty column answers `OPENAI_MODEL`.

The deciding case is display.
A job page has to be able to say "analysed with gpt-5.4-nano" about a job whose model OpenAI switched off a year ago.
That is the true answer, and if the factual question refused, display would break on exactly the jobs whose record matters most.

Asking whether a model may be *chosen* is the question that refuses, and only routes ask it.
By the time a run starts, a route has already said yes, so a bad model never reaches a stage.

**Refusal is a `ValueError` the routes translate.**

No module under `services/` imports `HTTPException` anywhere in this codebase, and `downloader.validate_url` already establishes the shape: raise with the message, let the route turn it into a 400.
The message is the part worth keeping in one place, because it should read identically whether it was hit creating a job, retrying one, or saving a template.
Importing a web framework into a decision module to save three lines at each call site would make every test of those rules a test that needs one.

**The module reads `OPENAI_MODEL` itself rather than being handed it.**

This is the one place the design deliberately does not follow `transcript_cache.identity_for`, which takes `model_size` as a parameter.
That parameter earns its place because the value genuinely varies: `PipelineDeps` injects it so a test can change it and prove a stored transcript stops being reused.
The fallback here does not vary at run time.
Handing it in would mean the two callers that ask - the pipeline and whatever renders a job - each state the rule "an unset analysis model means `OPENAI_MODEL`", which is the leak this module exists to close, only narrower.

**The catalogue lives in code, not in the database.**

A model becomes offerable only once somebody has checked it answers in the shape `beta.chat.completions.parse` requires, and the whole pipeline downstream trusts that the response parses.
That check is a code-and-test change, so the list it gates may as well be too.
A list an admin could edit would let one row break every analysis run in the app, with nothing to catch it before a run reached the stage.

Each entry carries an id, a label and a plain-English blurb, and one is marked default.
The blurb exists because "gpt-5.4-nano" and "gpt-5.4" mean nothing to somebody choosing between them.
The endpoint hands the catalogue over unchanged and the browser never names a model or a default of its own, because two catalogues that have to agree is one more than can be tested.

**An unset model means "made before this existed", and nothing else.**

Existing rows are left empty rather than backfilled.
We do not know what analysed a job from three months ago, and writing today's default into those rows would be a fabricated record - the same reasoning that leaves `source_key` NULL for jobs predating it, in ADR 0005.

To keep that meaning single, `create_job` fills in the default itself rather than each route remembering to.
Batch creation takes no settings at all and would otherwise leave the column empty, at which point empty would mean two things and neither could be told from the other.
Putting it in the one function every job-creating route already calls is what stops a route added next year from reopening the hole.

**Plain retry keeps its promise, or refuses.**

Retry re-runs the same job row with the same recipe, and it exists mostly to rescue runs the server lost: a pipeline is an `asyncio` task inside the web process, so a deploy kills every run in flight and `fail_stranded_jobs` marks them failed on the next boot.
A job whose recorded model has since been retired cannot be re-run on the same recipe, so it is refused rather than quietly run on the current default.
A different analysis model picks different clips.
Somebody retrying a job they liked and getting different clips back, with nothing said, has no way to find out why.

**Changing the model re-uses that same route rather than adding another.**

Plain retry takes an optional analysis model: given one, it validates it and writes it before re-running; given none, it keeps the stored one and refuses if that has been retired.
Re-running a job in place is one behaviour, and which recipe it re-runs with is a parameter of it.
A separate route would have to repeat the claim-and-reset sequence, whose correctness depends on the claim happening before the first `await` and which carries a long comment saying so.
That is not a sequence to hold two copies of.

## Consequences

- Resuming at the analysis step needs no new code.
  The download stage already fetches an existing `source.mp4` back before downloading, the transcribe stage already prefers the job's own transcript, and plain retry clears only the clips.
  A job that failed at analysis and is retried reaches analysis without a YouTube fetch or the GPU.
  Each stage asks whether its own output is already there, rather than the run resuming at an index, so this cannot get out of step with what is actually on disk.
- The three analyzer entry points take the model as a parameter instead of reading the setting, so `analyzer.py` stops reading global configuration.
- `OPENAI_MODEL` keeps a narrower job: the model for translation and caption suggestions, and the fallback for a job with none recorded.
  Those two are deliberately left alone.
  They are per-clip actions taken later from the job page, sometimes weeks after upload, and binding them to a dropdown seen once at upload time would make their model depend on something invisible at the moment they run.
  If they should be choosable, they want their own picker at their own moment.
- A test walks the AST of every module under `app/` and fails if anything other than `analysis_model.py`, `translator.py` and `caption_generator.py` names `openai_model`.
  `tests/test_storage_off_loop.py` does the same for storage transfers on the event loop.
  Without it the four rules re-scatter the first time somebody adds a route and copies the nearest-looking line.
- The job page offers the picker on any failed job and any complete one, rather than only when the failure was about the model.
  Deciding that would mean the frontend reading the wording of `JobRecord.error`, which would make an error message an interface, and rewording one a breaking change.
- A model cannot be A/B tested against another.
  The A/B endpoint takes prompt version ids, and the model is not on a prompt version.
  This is a real gap and a deliberate one: comparing two models on one video is worth building, and it is worth building as its own change rather than as a rider on this.
- A job that analyses nothing never records a model.
  Its empty column and a pre-feature job's empty column look identical in the database, and the mode is what tells them apart - which is why the question is answered by a module that is given the mode, and not by reading the column.
- What a job records is settled by one question rather than two.
  Asking separately "what is the default" and "may this mode record anything" lets a caller apply the first without the second, which is how a merge job came to be filed with a model and its page came to claim it had been analysed.
- Retrying with a new prompt puts the new job in a mode that analyses.
  That route already drops the manual segments the original was built from, so a manual job retried this way has nothing manual left about it; leaving the mode alone produced a job the analyze stage would be handed without a model to use, failing after the download and the transcription were paid for.
