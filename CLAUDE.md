# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Does

RegaMoment takes long-form video (YouTube URL or file upload) and uses AI to generate short-form clips for Instagram Reels, YouTube Shorts, and TikTok. It transcribes audio locally with Whisper, uses OpenAI to identify engaging segments, then extracts/crops/captions/exports clips.

## Development Commands

### Backend (Python/FastAPI, managed with uv)
```bash
cd backend
uv sync                                    # install dependencies
uv run uvicorn app.main:app --reload       # start dev server on :8000
```

### Frontend (React/Vite/Tailwind)
```bash
cd frontend
npm install                                # install dependencies
npm run dev                                # start dev server on :5173 (proxies /api to :8000)
npm run build                              # production build to dist/
```

### System requirement
`ffmpeg` must be installed system-wide (`sudo apt install ffmpeg`).

## Testing

Always run tests after implementing features or fixing bugs. If any tests fail, fix them before considering the work complete.

```bash
cd backend
uv run pytest tests/ -v                              # run all backend tests
uv run pytest tests/test_auth.py -v                   # single test file
uv run pytest tests/test_auth.py::test_me_authenticated -v  # single test function
```

Tests use **SQLite in-memory** (not PostgreSQL) via `aiosqlite`. The `conftest.py` overrides `DATABASE_URL` and FastAPI's `get_db` dependency. Key fixtures in `backend/tests/conftest.py`:
- `setup_db` (autouse) — creates/drops all tables around each test for full isolation
- `db` — yields a live `AsyncSession`
- `admin_user`, `approved_user`, `pending_user` — pre-seeded User ORM instances
- `admin_client`, `user_client`, `pending_client`, `anon_client` — pre-authenticated `httpx.AsyncClient` instances using `ASGITransport(app=app)` with session cookies
- `_no_stray_pipelines` (autouse) - replaces `pipeline.run_pipeline` with a no-op so a route test does not silently start a real download and transcription in the background. A test that genuinely wants a pipeline run marks itself `@pytest.mark.real_pipeline` (declared in `backend/pyproject.toml`) and stubs the stages it cares about itself

All async tests require `@pytest.mark.asyncio`.

The same suite runs in CI, defined once in `.github/workflows/tests.yml`.
It runs on every pull request, and `deploy.yml` calls it as a `test` job the build depends on, so a red suite stops the deploy before anything is built or shipped.
The frontend job builds and then runs `npm test`, which is the Vitest suite in `frontend/src/*.test.js`.

A stub standing in for a real tool must demand what the real tool demands, or it passes on code the real tool would reject. Pipeline stage stubs assert that their input video exists, the way ffmpeg and Whisper do; see `tests/test_retry_uploaded_source.py`.

## Architecture

### Backend (`backend/app/`)

FastAPI application. All commands run from `backend/` directory.

**Core modules:**
- `main.py` — App entrypoint, CORS, SessionMiddleware, router registration, startup schema migration, and `fail_stranded_jobs`, which marks every job still in a live status as failed on startup (nothing can be running when the process has just booted, so those are leftovers from a run the previous process took down with it)
- `config.py` — `pydantic-settings` loading from `.env` (singleton `settings`)
- `database.py` — Async SQLAlchemy engine, `AsyncSessionLocal`, `Base`, `get_db` dependency, and `get_session_maker` (the session factory as a dependency, for background tasks that outlive the request)
- `db_models.py` — All ORM models: `Tenant`, `TenantMembership`, `User`, `Session`, `Project`, `JobRecord`, `ClipRecord`, `TranscriptRecord`, `Tag`, and more.
It also owns the rule that every foreign-key column is indexed, as `index_foreign_keys`, applied to the metadata once at the bottom of the module.
PostgreSQL indexes a primary key and a unique constraint and nothing else - a foreign key gets none - and this schema had exactly one index on it, on `jobs.source_key`.
That left every parent-to-children read as a scan of the whole child table: the job list's `COUNT` of a job's clips, run once per job on the page; the job page's clips and their exports; and every `ON DELETE CASCADE`, which has to find the referencing rows before it can remove them.
Measured on PostgreSQL 16 with 2,000 jobs, 20,000 clips and 80,000 exports: a 20-job dashboard page 13.1 ms against 4.3 ms, a job's own page 21.1 ms against 7.5 ms, and deleting one job 70.4 ms against 1.5 ms.
The rule is applied to the metadata rather than written out column by column because the gap it closes is one nobody notices - a table added later would arrive with the same hole and no reviewer would think to ask - and it skips a column that already leads a primary key or a unique constraint (`tenant_memberships.tenant_id`, `job_tags.job_id`, `tags.user_id`), where a second index would only cost writes.
`jobs.created_at` is indexed on its own account, because it is what every job list is ordered by.
`backend/tests/test_schema_indexes.py` pins that no foreign key is left unindexed, that none duplicates one that already leads, that the planner really answers the hot queries with an index rather than a scan, and that startup builds them on a database that already has the tables
- `models.py` — Pydantic request/response models. A job has two wire shapes and they are not the same thing: `JobOut` is a job on its own page - every clip, every export, the scene data, the settings it was launched with - and `JobSummaryOut` is a job in a *list* of jobs, which is a card showing a title, a status, a time, a project, some tags and one number: how many clips. A list used to answer with the full record of every job on the page, so a page of twenty jobs fetched, serialised and sent every finished clip's metadata and every scene of every scene-mode job for the dashboard to read one integer out of. Measured on twenty jobs of eight clips with four exports each: 228 KB in 67 ms against 9.7 KB in 30 ms, and with 400 scenes on each of those jobs 2.9 MB in 290 ms against 9.7 KB in 16 ms. `backend/tests/test_job_list_payload.py` pins the shape rather than a byte count, because the shape is the reason for the size.
`JobOut` reports `scene_count` rather than the scenes themselves, for the same reason one step down: a job's page says "(N detected)" beside a button, and the picker behind that button fetches the scenes from `GET /api/jobs/{id}/scenes` when it opens, so shipping the array with the page sent it to be counted and then fetched again.
On a 400-scene job that page's response is 13.4 KB against 132.8 KB, in 11.6 ms against 18.7 ms.
The count is counted in Python from the column rather than asked of the database, because a JSON array's length has no portable SQL form over a `TEXT` column - SQLite's `json_array_length` takes text and PostgreSQL's needs a `json` cast - and a stored `scene_count` column would be a second source of truth that can drift from the array it counts. So the read of `scene_data` stays and the parse-encode-and-send of it goes, which is the larger half; `backend/tests/test_scene_payload.py` pins the page carrying the count and not the array.
- `job_repository.py`, `clip_repository.py`, `project_repository.py`, `tenant_repository.py`, `transcript_repository.py` — Aggregate persistence modules. Async query/mutation functions that flush; callers own the transaction boundary (`db.commit()`). Scoped reads compose the tenant-scope seam. `list_user_jobs` returns `JobListing` rows - a job plus a clip count from a correlated `COUNT` subquery - rather than jobs with their clips loaded, and it reads only the columns a listing shows: a job's scene data, stage timings, manual segments and caption/audio/overlay/story settings stay in the database. Those columns are deferred, so a listing row is for `JobSummaryOut` and nothing else - touching a deferred attribute on one costs a second query, and in an async session it raises rather than silently issuing one.
There is a third way to fetch a job, for the commonest reason of all: to decide whether the caller may have what they asked for.
`get_job_access` answers with an *access row* - the three columns `tenant_scope.can_read_job` reads (id, owner, project) and no relationships at all.
`get_job` is the whole graph: the job, every clip, every export of every clip, the tags, the project, the prompt version and the creator, six queries and the job's own scene data, which runs to hundreds of kilobytes on a long video.
Serving one clip file or one scene thumbnail used to pay all of that to answer a yes/no question - and the scene picker fires one thumbnail request per cell in its grid, while a video player fires one per range request.
Measured on a 20-clip, 80-export, 400-scene job: 7 statements and 10.8 ms per clip download against 3 and 4.6 ms, and 7 statements and 12.1 ms per thumbnail against 3 and 4.2 ms.
An access row is for the decision alone: reading anything else off it raises, the same rule as a listing row.
A handler that already holds a clip needs neither, because `clip_repository.get_clip` loads the clip's job - those check access against `clip.job`, which costs nothing (a clip endpoint went from 10 statements to 5, and the per-clip cost of the batch delete and merge endpoints from 10 to 5).
`backend/tests/test_job_access_row.py` pins the query shapes, that access is still refused, that a job's own page still carries everything, and - by walking the AST of every route module - that no handler holding an access row reads anything else off it, because that mistake surfaces as a 500 in production rather than as a red test.
The clip library asks for a job a fourth way, and it is the same idea again.
A library card shows a clip and *names* the job it came from - the job's title, its project, its tags - so `clip_repository.search_clips` loads the job behind each clip as a **caption row**: id, title, project_id, nothing else.
It used to load whole job records, which on a page of twenty clips from twenty scene-mode jobs meant 2.9 MB of `scene_data` read out of the database to print twenty titles, for a response of 18.8 KB (14.0 ms against 11.9 ms in SQLite; the gap widens on a real Postgres, where those bytes cross a network).
Reading any other column off one of these jobs raises, the same rule as a listing row and an access row.
`clip_repository.max_clip_index` answers the one question a route used to walk a job's whole clip collection for - the highest index, to number a new clip - as a scalar `SELECT max(...)`; `POST /api/clips/{id}/split` went from 17 statements to 13 on a 20-clip, 80-export job by asking it instead of loading the job graph.
`backend/tests/test_clip_library_payload.py` pins both: the caption row's shape, a card still carrying what it shows, the split not loading the job's other clips, and the new half still being numbered from the highest existing index.
The fifth way is an access row with one more column on it, for the one endpoint that wants the heaviest column in the schema.
`get_job_scenes` answers with a **scene row** - the three access columns plus `scene_data` - and `GET /api/jobs/{job_id}/scenes` takes it.
That endpoint used to fetch the whole job graph to read one column: on a 20-clip, 80-export, 400-scene job, 7 statements and 25.4 ms against 3 and 11.8 ms in SQLite, and the fetch itself 7.95 ms against 1.76 ms on real PostgreSQL 16, where `scene_data` alone is 123 KB.
Reading anything else off a scene row raises, and the AST guard in `test_job_access_row.py` covers both row shapes from one walk - it now carries a table of fetch function to the columns that fetch loads, so a sixth shape is a line rather than a second walk.
`backend/tests/test_scene_payload.py` pins the query shape, the row's columns, access still being refused, and the page's count agreeing with the picker's list.
Two endpoints are handed a *list* of clips rather than one - deleting a selection and merging one into a compilation - and a list is resolved in one go rather than an item at a time.
`clip_repository.get_clips` answers with the whole batch (the clips, their exports, their jobs: three statements however long the list is) and `auth.can_access_jobs` decides the batch, asking for a project and for the caller's role in that project's tenant once per *distinct* project rather than once per clip - which for a selection out of one job is once.
`routes/clips.py`'s `_batch_clips` is the one place both endpoints go through, and it refuses the whole batch on the first clip that is unknown or not the caller's, the two being indistinguishable to the caller on purpose.
The batch is also deleted in one flush, so the session sends one statement per table instead of a round trip per row.
Measured on a 20-clip delete: 102 statements against 7, and 80.2 ms against 8.7 ms of database time on real PostgreSQL 16.
The batch's *files* go the same way, and that is the larger half of the endpoint: removing a clip's files is a listing of a directory, and the listing is charged per sweep rather than per clip, so twenty clips used to mean twenty listings of the same directory on each side - twenty `glob`s of the job's clips directory on the event loop, and twenty paged `LIST`-plus-`DELETE` round trips at the object store.
Every clip of a job is filed under the job's own clips prefix, so the whole selection is one sweep per *job*: `storage.unlink_prefixed_in_thread` reads the directory once and unlinks what matches, and `storage.delete_prefixes_in_thread` lists the job's clips prefix once and deletes, per page, the keys under any of the named clips.
Measured on a 20-clip job holding 181 objects: 40 store requests and 164.9 ms against 2 and 59.6 ms on MinIO over loopback, and 4.2 ms of directory scanning against 1.7 ms - which used to be on the loop.
A selection spanning two jobs is two sweeps, because the only prefix two jobs share is `jobs/` and listing under that is the whole bucket.
`backend/tests/test_batch_clip_endpoints.py` pins the statement count not moving with the size of the batch, the role being asked for once, the batch being refused whole with nothing deleted, the order the request asked for surviving a single `IN` query - a compilation is the clips in the order they were named - and the sweep count following the number of jobs rather than the number of clips while a clip nobody named keeps every file and object it had.
- `tenant_scope.py` — The one home for tenant visibility + access rules. Query predicates (`visible_jobs`, `library_clips`, `visible_projects`, `visible_transcripts`) return SQLAlchemy boolean expressions for `.where(...)`; access grants (`can_read_project`, `can_write_project`, `can_read_job`) are pure decisions given a tenant role (async DB wrappers live in `auth.py` and delegate here). It also owns the *scope* vocabulary a stored transcript is filed under - `transcript_scope` decides it, `scope_path` turns it into a path component - because a second home for tenant visibility is how two of them end up disagreeing.
- `auth.py` — Google OAuth via Authlib, session-based auth, dependency functions (`get_current_user`, `require_approved`, `require_admin`). `can_access_jobs` is the async wrapper around `tenant_scope.can_read_job`, and it takes a *list* of jobs because the batch endpoints hand it one; `can_access_job` is that function with a list of one. The project lookup is a `db.get`, so a caller that already holds the project - anything that fetched its job with `job_repository.get_job`, which eager-loads it - pays nothing for it
- `seed.py` — On startup, promotes `ADMIN_EMAIL` user to admin role
- `event_bus.py` — In-process asyncio pub/sub for SSE progress events
- `worker.py` — `ThreadPoolExecutor` wrapper (`run_in_thread`) for CPU-bound work, plus `run_transcription_in_thread`, which claims an asyncio GPU lock *before* asking for a thread so a job waiting its turn to transcribe holds no pool slot. Optional `on_queued`/`on_started` callbacks let a caller tell the two apart: `on_queued` fires only when the GPU is already busy, `on_started` when the lock is actually acquired

**Routes** (`backend/app/routes/`): All under `/api`. Major routers: `auth`, `admin`, `jobs`, `clips`, `clip_library`, `projects`, `prompts`, `tags`, `tenants`, `templates`, `audio`, `overlays`, `watermarks`, `social`, `tts`, `notifications`, `health`.

**Services** (`backend/app/services/`): Stateless functions, each wrapping one pipeline stage:
- `pipeline.py` — Orchestrator: a fold over `Stage` objects, each carrying the dual emit-to-`event_bus` + save-to-job-record pattern. Every mode - standard, story and manual - shares one per-clip path: each builds `ClipSource` instances carrying 1 or N segments, and nothing downstream branches on the mode. External surface (don't change without updating `routes/jobs.py`): `run_pipeline(job_id, source, deps=...)` (launched as `asyncio.create_task`), `request_cancel(job_id)`, `is_cancel_pending(job_id)`, `claim_pipeline(job_id)`, `release_pipeline(job_id)`, `is_pipeline_running(job_id)`, `running_pipeline(job_id)`, `JobCancelledError`. Every route that launches a pipeline takes the session factory as a request dependency (`get_session_maker`) and passes it in through `deps`, because the pipeline outlives the request and opens its own sessions - reaching for the module-level factory instead would point a background run at a different database than the request used. `pipeline.py` also owns the in-process set of jobs with a run actually in flight: a caller claims a job before starting a pipeline and the run holds that claim until it ends, however it ends. A job's status cannot answer "is this running?", because a run stranded by a restart sits in a live status with nothing behind it, and retry has to stay open to those to rescue them.
  Its transcribe stage tries three things in order - this job's own transcript, a stored transcript of the same video by the same model, then Whisper - and files a fresh one the moment transcription succeeds rather than at the end of the run, so a job cancelled or failed later still keeps the expensive part. The job's own transcript comes first because it is the only one that can carry corrections a user made. A job carrying `force_transcribe` skips both reuse steps and replaces the stored entry with what it produces, which is the escape hatch for a stored transcript that is wrong in a way the store cannot detect; see CONTEXT.md.
- `pipeline_runner.py` — Stage-execution primitives shared by the pipeline: `Stage` protocol, `run_stages` (with cancellation checks), `ProgressReporter`, and `JobCancelledError`. `run_stages` is the one place every stage passes through, so it is also the timing seam: it times each stage and reports the duration through an awaited `on_stage_finished(name, seconds)` callback, fired in a `finally` so a stage that raises is still timed. `pipeline.py` uses that callback to write the job's `stage_timings` as each stage ends.
- `clip_renderer.py` — The Clip-rendering module: the single home for turning source time ranges into a captioned, platform-exported clip (cut-and-crop → optional caption → optional multi-segment merge → optional audio mix → optional intro/outro overlays → export per platform → export records). Owns threading and storage-key construction; callers supply an optional `on_step` progress hook and persist the returned export records. Used by both `pipeline.py` and the clip-editing route handlers. Every render writes one uncaptioned video for the whole clip - `{name}_cropped.mp4`, stitched from the per-segment crops when there is more than one segment - and reports it as `RenderResult.edit_base`. Callers store that name on the clip (`ClipRecord.edit_base_filename`), because the endpoints that re-encode a clip later have to start from the file the render actually wrote rather than a name guessed from the clip's segment count; see ADR 0004. A render also clears its clip's intermediates from the previous render first, so a clip re-rendered into fewer segments leaves nothing behind for a later step to mistake for part of it. A render writes three files for the clip under fixed names, and they are three different things: `{name}_cropped.mp4` is the edit base (no captions, no decoration), `{name}_captioned.mp4` is the clip's body (captioned, still undecorated - what a compilation stitches), and `{name}_preview.mp4` is the finished clip (body plus music and intro/outro), which is what `preview_url` points at. The preview is snapshotted at the *end* of the render because it is the only version of a clip most people watch, and one that silently omits the music track they just added reads as a failed mix; it is a separate file from the body because a compilation built from decorated clips would play the intro once per clip. See ADR 0006.
- `source_cache.py` — What identifies "the same video". `source_key_for_url` turns a YouTube link into `youtube:{video_id}`, normalising away short links, timestamps, playlists and share tracking, and returns `None` for anything it cannot identify. `SourceDigest` builds `sha256:{hex}` for an upload from the chunks as they stream past, because re-reading a multi-gigabyte file to hash it later would cost more than the reuse it enables. Every path that creates a job from a video sets `JobRecord.source_key` from one of the two; a job with no key (including every job created before the column existed, and a clip-merge job, which is about no single video) means "unknown video" and takes part in nothing keyed on the video. `source_key_path` is the one sanctioned way to turn a key into a path component - `youtube/{id}`, `sha256/{hex}` - so anything stored per video composes it instead of splitting the key itself; the colon stays in the stored key but never reaches a filename or an object key. See `docs/adr/0005-a-source-key-names-the-video-behind-a-job.md`.
- `transcript_cache.py` — Reusing a transcript across jobs about the same video. A stored transcript is identified by `(source_key, model_size, scope)` and always holds raw, unmodified Whisper output for that model - a user's corrections belong to the job they edited and are never written here. `identity_for` returns `None` for a job whose video we cannot name, and such a job neither reads nor writes an entry. `fetch` deletes a row whose transcript has gone missing or will not parse and reads as a miss; `store` writes the object before the row and absorbs a conflicting concurrent insert. Nothing in the module raises: a cache is an optimisation, and a broken one degrades to the uncached path. See ADR 0006.
- `downloader.py` — `yt-dlp` Python API. Passes `noplaylist`, so a watch link carrying `list=` fetches the one video it names rather than the playlist's first entry. The source key is read from `v=`, so without this the job — and the transcript filed under that key and reused by every later job about that video — would be named after a video the bytes are not of.
- `transcriber.py` — `ffmpeg` audio extraction → `faster-whisper` with word-level timestamps (model is a cached singleton). `active_runtime()` reports the device and compute type actually in use, which is not always the configured pair: the model falls back to CPU when the GPU is unavailable, and a stored transcript records what really ran.
- `analyzer.py` — OpenAI structured outputs (`beta.chat.completions.parse`) with `AnalysisResponse` Pydantic model
- `cropper.py` — Cutting one range of the source and cropping it to 1080x1920, in a single ffmpeg pass: OpenCV Haar cascade face detection (sampled every 30th frame) decides where the 9:16 window sits, and `crop_range_to_vertical` then seeks, trims, crops and scales in one command. The cut used to be a stage of its own (`extractor.py`, now gone) that wrote the range out at the source's own resolution purely so the crop could read it back and encode it again - two full encodes per segment and an intermediate the size of the range on disk, for one segment of finished video. Measured on 15s of 1080p: 7.4s over two passes against 3.7s over one. Because the search now reads the whole source rather than a cut-out copy of the range, `detect_face_center_x` takes `start`/`end` and looks at nothing outside them - without that it would decode minutes of video to place a window over seconds of it, and could place it around a face the clip does not contain. The search is the one part of the stage that reads the video itself, so it is kept off work that cannot change the answer: frames between samples are taken with `grab` rather than `read` (no colour conversion, no frame copy), each sampled frame is searched on a copy shrunk to `DETECT_WIDTH` with the minimum face size shrunk to match, and a source no wider than the 9:16 window is not searched at all because its only possible offset is 0. `tests/test_face_tracking.py` pins the placement, the range bound, the frames-not-decoded property and - with real ffmpeg - that the stage leaves no intermediate behind
- `captioner.py` — Generates ASS subtitle file with `\kf` karaoke tags → `ffmpeg` burn-in
- `merger.py` — Stitches several videos into one, either as plain cuts or with crossfades (`xfade` + `acrossfade`).
  A plain cut adds nothing to the pictures - it only decides which one follows which - so `concat_copyable` asks whether the clips already agree on every codec parameter (`ffmpeg_utils.probe_spec` on each, compared for exact equality), and when they do the join is ffmpeg's concat demuxer with a stream copy rather than a filter graph and a full re-encode.
  Clips out of this pipeline's own crop and caption stages agree by construction, which is the case worth being fast: measured on four 20s clips of 1080x1920, 9.11s against 0.53s.
  Exact equality is the bar because a copy-concat writes one set of H.264 sequence parameters for the whole track - the first clip's - and clips that disagree on resolution, pixel format, frame rate, profile or level give a file that probes fine and falls apart on playback; anything short of agreement falls back to the `concat` filter, which is what this stage always did.
  A crossfade always re-encodes, because it really does make new pictures at every join.
  Both filter paths build a single graph over all the inputs, so the material is encoded exactly once however many clips there are. Crossfades used to be folded in a pair at a time, which re-encoded everything joined so far at every join and made the cost grow with the square of the clip count - six eight-second clips spent 30s of encoding on 45s of output, against 10s now. The price is that `build_crossfade_command` has to work out where each join lands on the running timeline instead of measuring an intermediate file: every fade eats `fade_duration` of running time, so each offset is the previous one plus that clip's duration minus the fade.
  `tests/test_crossfade_merge.py` pins the one-encode property and the resulting length with real ffmpeg, and `tests/test_cut_merge.py` pins the copy decision, the copied file decoding cleanly packet by packet, its length being the plain sum of the parts, the sound not drifting off the picture across joins, the concat list being cleaned up even when ffmpeg fails, and the re-encode fallback
- `overlay.py` — Putting an intro and/or an outro either side of a finished clip, with ffmpeg's concat demuxer and a stream copy. A stream copy only joins pieces that already agree on their codec parameters, and this module used to buy that agreement by re-encoding all three pieces - including the clip, which is the long one and which the stages above have already encoded into exactly the shape wanted. The direction is now reversed: `ffmpeg_utils.probe_spec` reads the clip's own width, height, frame rate, pixel format, H.264 profile and level, and audio rate and channel count, and the intro and outro are built to match, so the clip goes into the concat straight off disk. `MediaSpec` and `probe_spec` live in `ffmpeg_utils.py` rather than here because the merge stage asks the same question - whether a set of files can be stapled together without being re-encoded - and two homes for that answer is how the two stages end up disagreeing about it; `ffmpeg_utils` also owns `write_concat_list` and `build_concat_copy_command`, which both stages use. Measured on 30s of 1080x1920 with a 2s intro card: 5.62s against 0.92s. Profile and level are pinned on the segments rather than left to libx264 because they live in the H.264 sequence header and a copy-concat keeps only the first segment's for the whole track. A clip that is not h264, or that carries no audio for the intro's silence to sit beside, is not concat-ready and still takes the old re-encode - the spec is then read back off *that* file, so the pieces match whichever path produced the main one. With neither intro nor outro there is nothing to join and the clip is remuxed rather than re-encoded. `tests/test_overlay_concat.py` pins these with real ffmpeg, and it checks the joined file by decoding every packet: segments whose sequence headers disagree produce a file that probes fine and falls apart on playback
- `exporter.py` — Platform-specific ffmpeg encoding presets (bitrate/audio/fps differ per platform)
- `scene_detector.py` — Splitting a video into scenes (PySceneDetect) and cutting the one picture that stands for each. A scene thumbnail is only ever drawn in the scene picker's grid, a cell a couple of hundred pixels across, and it used to be written at the source's own resolution at near-lossless quality - a full 1920x1080 JPEG per scene, and an hour of detected video runs to hundreds of them. `build_thumbnail_command` caps the width at `THUMB_WIDTH` with `scale='min(480,iw)':-2`: the `min` leaves a source narrower than the cap alone rather than blowing it up, and the `-2` height follows the aspect ratio and stays even, which 4:2:0 chroma needs. Measured on 60 scenes of a 2-minute 1080p source: 110.6 KB per thumbnail against 9.1 KB, and on high-detail content 1.15 MB against 12.1 KB. `write_scene_thumbnails` is the one home for a job's thumbnails - the pipeline's scene stage and `POST /api/jobs/{id}/detect-scenes` both go through it - and it cuts `THUMB_CONCURRENCY` at once instead of one after another (18.3s against 7.0s over those 60 scenes; the win narrows on a very large source, where seeking dominates). The bound is the CPU pool's own width, so a fan-out over hundreds of scenes cannot queue up hundreds of concurrent uploads behind it either. A scene that fails to yield a thumbnail is left without one and the rest carry on, which is what the listing endpoint already expects. The pictures were also unreachable: they were advertised as `/api/clips/{job_id}/scenes/scene_000.jpg`, which no route could answer - the clip download route's `{filename}` matches one path segment and rejects any name carrying a slash - so every thumbnail the scene stage cut was a 404 in the picker. `GET /api/jobs/{job_id}/scenes/{index}/thumbnail` serves them now, from the object store when there is one and off local disk otherwise. `tests/test_scene_thumbnails.py` pins the width cap and the size against a full-resolution cut with real ffmpeg, the fan-out, the per-scene best-effort failure, and that the advertised URL is answered
- `storage.py` — Pluggable local/S3 storage behind a single `StorageBackend` protocol. Two adapters: `LocalStorageBackend` (no-op for upload/download/delete/delete_prefix/delete_prefixes, returns `None` from `stream()` so route handlers fall through to local file responses) and `S3StorageBackend` (boto3 with path-style addressing — works against AWS S3, Cloudflare R2, self-hosted Garage on TrueNAS, MinIO, or any S3-compatible store). Callers use `get_storage_backend()` to fetch a lazily-initialised singleton; object keys come from the `storage_keys` builder module rather than inline f-strings. A `FakeStorageBackend` in-memory adapter is provided for tests. The backend is currently configured for Garage on TrueNAS.
  The adapters' `upload`/`download` are blocking, so no coroutine may call them directly: `upload_in_thread`/`download_in_thread` are the async seam, and every transfer in the app goes through them - the pipeline's, the clip renderer's, the transcript cache's, and every route handler's. A transfer on the event loop stops the whole process for as long as the bytes take - no request served, no SSE stream answered, not even the pipeline's own progress events - and a source video is allowed to be two gigabytes. A route handler is a coroutine on that same loop, so `POST /api/jobs` storing an upload or `GET /api/jobs/{id}/download` pulling every export back has exactly the same effect as the pipeline doing it. `copy_in_thread` is the same rule for the local file copies, which are of whole videos too.
Removing is the same rule again, and it is the one that hid the longest, because a delete moves no bytes and so reads as free: `delete_in_thread` is still a round trip the whole process waits out, and `delete_prefix_in_thread` is not one request at all - it pages a listing of everything filed under the prefix and sends a batched delete per page, so what it costs is a property of the job rather than a constant.
A finished job is its source video, its transcript, a thumbnail per scene and seven objects per clip.
Measured against MinIO on loopback, deleting a 200-object job froze the loop for 78 ms and a batch delete of twenty clips - one prefix sweep each, serial - for 168 ms, with nothing else served in either; a store reached over a network is worse.
Because the listing is what a sweep costs and it is charged per sweep rather than per object, a caller removing several things filed under one parent asks for one sweep: `delete_prefixes_in_thread` takes a root to list and the prefixes under it that may go, and every prefix must sit under that root - a root the prefixes do not share would list far more than the caller means.
`rmtree_in_thread` is the local half of that: a job's directory holds every file every render of every clip wrote, and removing it is one system call per file.
`unlink_prefixed_in_thread` is the local half of the plural one - one scan of a directory, unlinking the files whose names begin with any of the given prefixes - and it leaves a directory that is not there alone, because in local mode a job's whole directory may already have gone.
Serving is the last method of the protocol and the busiest: `stream_in_thread` is the seam for `stream`, which hands back a response rather than a file and so reads as free twice over - it moves no bytes of its own, and Starlette already drains the chunks it does return in a worker thread.
What the caller waits for is the `GET` to the store: one round trip, on whatever thread called it, once per range request a video player makes and once per cell in the scene picker's grid.
Measured against MinIO on loopback, a grid of 60 thumbnails froze the loop for 2.8 ms a request and 217 ms in total, and fetching them concurrently took 282 ms with the loop stopped throughout against 142 ms with it free.
They use `asyncio.to_thread` rather than `worker.run_in_thread`, because that pool has four slots and belongs to ffmpeg and Whisper; a network transfer parked in one of them would stall unrelated jobs' encoding. `backend/tests/test_storage_off_loop.py` pins that no transfer, removal or stream open runs on the loop thread, that the loop keeps ticking through a slow one, that a threaded stream still carries the request's range and the object's bytes, that an empty prefix list removes nothing (rather than reading as "everything under here"), and - by walking the AST of every module under `app/` - that nothing outside `storage.py` names `upload`/`download`/`delete`/`delete_prefix`/`delete_prefixes`/`stream` at all.
A `db.delete(...)` is let through by its receiver, because the SQLAlchemy session's removal is not a network call the loop waits on; anything else naming `delete` is flagged and has to justify itself in that test. `json_io.py` is the same rule for this app's JSON documents, which are read and parsed rather than moved.
- `zip_stream.py` — Handing a zip archive to the client as it is built. `GET /api/jobs/{id}/download` bundles every export of every clip in a job, and those are videos: twenty clips exported to four platforms is eighty files and well over a gigabyte. That archive used to be assembled into a `BytesIO`, so the whole of it sat in the process's memory before the client received a byte, and two people downloading at once paid it twice. `stream_zip` writes into a sink that holds only what has not yet been yielded, so the peak is one chunk however large the archive is - measured on 200 MB of exports: 231 MB against 2.2 MB, and the first chunk arrives immediately instead of after the last file is read. The route feeds it an async generator that fetches each export from the object store just before it goes in, one file ahead of the client rather than all of them up front, and it settles the archive's contents from the ORM *before* returning, because the generator runs after the request's DB session is gone. Entries are stored rather than deflated (already-compressed H.264) and each chunk's read and CRC happen in a worker thread, for the same reason every storage transfer does. The sink deliberately offers neither `seek` nor `tell`: that is what makes `zipfile` record each entry's size and CRC in a data descriptor after its bytes instead of seeking back to patch the header, which is the whole trick. `tests/test_zip_stream.py` pins the memory ceiling, the laziness, the recorded sizes and CRCs, and that entries keep their modification time rather than defaulting to 1980
- `json_io.py` — Reading and writing this app's JSON documents without stopping the server, and the one home for what those documents look like on disk.
  A transcript is the largest thing here that is not video: an hour of speech is about nine thousand words, each with a start, an end, a text and a confidence, and that is roughly 700 KB.
  `read_json`, `read_bytes`, `read_model`, `write_json`, `write_model` and `copy_text` each do their whole job - the disk access *and* the parse or serialise - in one `asyncio.to_thread` hop, so a caller never pays two and never pays either on the event loop.
  That is `storage.upload_in_thread`'s rule applied to the files that never leave the machine, and the pool choice is the same: `worker.run_in_thread` has four slots and belongs to ffmpeg and Whisper.
  `read_*` answer `None` for a file that is not there, because on every path here a missing transcript is an ordinary answer rather than an error.
  The documents are written compactly, with the tight `(",", ":")` separators rather than `json.dumps`' padded defaults, so a stored file is byte-for-byte what a JSON response of the same data would be - which is what lets `GET /api/jobs/{id}/transcript` hand the stored bytes straight back instead of parsing them into Python for FastAPI to walk with `jsonable_encoder` and encode all over again.
  That endpoint used to build the document a second time on the event loop, at 121 ms a request for an hour of speech: 11 ms parsing, 91 ms encoding the walk, 16 ms re-encoding, with nothing else served in between.
  It is 8 ms now, and a coroutine that wants a turn every millisecond gets one - measured over five requests, 0.008 turns per millisecond against 0.5.
  Indenting these files also cost 72% more bytes on disk, in the object store and on the wire, and four times as long to serialise (65.6 ms against 14.7 ms).
  `backend/tests/test_transcript_off_loop.py` pins the response being the stored bytes unchanged (the test file is deliberately an indented one, the shape every transcript written before this carries, because that is the formatting a parse-and-re-encode cannot preserve), a freshly written transcript matching a `JSONResponse` of it byte for byte, the loop staying free, the parse happening off the loop thread, and - by walking the AST of every route module - that no handler names `read_text` or `write_text` at all.
- `upload_io.py` — Receiving an uploaded file onto disk, and the one home for what an upload is allowed to cost.
  Everything a user uploads here is media - a source video, an intro card, a music bed, a logo - and the ceiling is two gigabytes.
  `stream_upload_to_disk` moves one `CHUNK_SIZE` at a time and does the writing through `asyncio.to_thread`, so the process holds one chunk however long the file is and the loop keeps serving everything else while the bytes land: measured on a 400 MB upload, 210.2 MB of peak memory against 2.1 MB, and the longest stretch with the loop blocked 5.1 ms against 0.9 ms.
  Three endpoints - project overlay, audio track and watermark - used to `await file.read()` the whole upload into one `bytes` object and `write_bytes` it, so one request cost as much memory as the file was long and two at once cost it twice; they also had no size limit at all, which is the same helper's other job.
  A caller passes the bound and gets `UploadTooLargeError` the moment the count passes it, with the partial file already removed, so a refused upload leaves nothing behind for a later step to mistake for a whole one and the rest of the body is never pulled across.
  `on_chunk` is the hook for the one moment the whole file is in our hands: `POST /api/jobs` takes the source digest there rather than reading gigabytes back off disk afterwards (see `source_cache.py`).
  The pool choice is `storage.upload_in_thread`'s, for the same reason - `worker.run_in_thread` has four slots and they belong to ffmpeg and Whisper.
  `ffmpeg_utils.probe_duration` is the shared answer to "how long does this media file run", and it is blocking like every other ffprobe call, so an async caller hands it to a thread: the overlay and audio endpoints used to run it inline and freeze the whole server for the length of a probe (68 ms on an 87 MB video).
  `backend/tests/test_upload_streaming.py` pins the memory ceiling, the writing happening off the loop thread, the digest hook seeing every byte in order, the refused upload leaving no file and reading no further, the three asset endpoints reporting the size they streamed and answering 413 past the limit, and - by walking the AST of every route module - that no handler makes a bare argument-less `.read()` call.
- Additional: `queue_manager.py`, `audio_mixer.py`, `tts.py`, `watermark.py`, `translator.py`, `caption_generator.py`, `subtitle_generator.py`, `ffmpeg_utils.py`, `notifier.py`, `storage_keys.py`

### Frontend (`frontend/src/`)

React 19 + Vite + Tailwind v4 + React Router v7. Authenticated multi-page SPA.

- `contexts/AuthContext.jsx` — Global auth state, wraps app
- `jobStatus.js` — `statusLabel()`, the one place a stored job status is turned into text for a person, so a multi-word status like `waiting_for_gpu` never leaks underscores into the UI
- `api.js` — Fetch wrappers + `EventSource` subscription
- `hooks/useSSE.js` — React hook managing SSE connection state
- `clipSegments.js` — The arithmetic of a clip made from several ranges of the source video, kept out of the editor component so it can be tested on its own. Two timelines meet here and confusing them is the recurring bug in this area: *source time* is a position in the original video, *clip time* is a position in the rendered clip with the gaps taken out. A clip's duration is the sum of its ranges while its hull spans the gaps too, so for a multi-segment clip the two differ. Adding, removing, reordering and validating ranges live here as well, with the validation mirroring what the backend enforces so a user is told at the point of editing rather than by a failed save

**Routes** (from `App.jsx`): `/login`, `/pending`, `/` (dashboard), `/jobs/:jobId`, `/projects/:projectId`, `/clips` (library), `/ab-test/:jobIds`, `/tenants/new`, `/tenants/:tenantId`, `/admin`, `/profile`

No lint or format scripts are configured for the frontend.
`npm test` runs Vitest (`npm run test:watch` to watch); `frontend/src/clipSegments.test.js` holds the project's first frontend tests, and the `frontend` job in `.github/workflows/tests.yml` runs them on every pull request.

## Key Patterns

- **PostgreSQL via async SQLAlchemy**: Database is the primary data store. `database.py` provides the async engine; `db_models.py` defines ORM models. Tests substitute SQLite in-memory.
- **Schema migration via raw SQL**: `main.py` runs `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` on startup instead of Alembic migrations.
Indexes are not written out that way: `create_missing_indexes` issues `CREATE INDEX IF NOT EXISTS` for every index the models declare, so the list cannot drift from `db_models` and a generated one arrives without anyone hand-writing it.
`create_all` only builds an index alongside a table it is creating, which means an index added to a model afterwards never reaches a database that already has that table - and that is every deployed one.
- **Google OAuth + session auth**: `auth.py` handles login via Authlib. Sessions stored in the `sessions` DB table, delivered as `session_id` cookies. Three levels: `get_current_user`, `require_approved`, `require_admin`.
- **Multi-tenancy**: Users belong to tenants with roles (`owner`, `admin`, `member`, `viewer`). `User.active_tenant_id` tracks workspace context. Projects/jobs are scoped to tenants.
- **User roles**: `pending` → `approved` → `admin`. New users start as `pending` until an admin approves them.
- **No Celery**: Pipeline runs as `asyncio.create_task`. CPU-bound work (ffmpeg, whisper) runs in `ThreadPoolExecutor` via `run_in_thread()`.
- **SSE for progress**: `event_bus.py` is an in-process pub/sub. The pipeline publishes events; the `/api/jobs/{id}/events` SSE endpoint streams them to the browser.
- **All video processing uses ffmpeg subprocess calls** (not MoviePy). Each service constructs and runs an ffmpeg command.
- **Every MP4 that can be served must be faststart**: pass `FASTSTART_ARGS` from `services/ffmpeg_utils.py` on any ffmpeg command whose output a browser can reach, including stream copies. That means the preview - whichever stage's output ends up as `{name}_captioned.mp4` (cropper, captioner or merger) - the per-platform exports, and any file that can *become* one of those, such as `overlay`'s output when there is nothing to concatenate - it is a stream copy of the clip, and a stream copy still needs the flag. With the moov atom after mdat a browser cannot report the duration until it has downloaded the whole file, so a long clip shows as 0:00. `backend/tests/test_faststart.py` pins the box order per stage with real ffmpeg. Purely internal intermediates that are always deleted - `overlay`'s prepared intro/outro segments, which exist only as concat inputs - do not need it; adding it there costs a full extra pass over a file nothing plays.
- **Whisper model is a module-level singleton** in `transcriber.py` — loaded once on first use.
- **Pluggable S3-compatible storage**: `services/storage.py` exposes a single `StorageBackend` protocol with `LocalStorageBackend` and `S3StorageBackend` adapters, configured via `STORAGE_BACKEND`. Production currently points at a Garage instance on TrueNAS; the same code path works against Cloudflare R2 or AWS S3. When `s3` is enabled, the pipeline uploads persistent files (source videos, transcripts, final exports, project assets) after each stage; in `local` mode all storage operations are no-ops because files already live at their canonical `data_dir` paths. Routes serve `stream()` results directly when remote returns a `StreamingResponse`, falling back to local `FileResponse` when it returns `None`. Object keys are constructed via `services/storage_keys.py` builders (e.g., `storage_keys.job_source(job_id)` → `jobs/{job_id}/source.mp4`) so the path layout is one-edit changeable. A builder that files something per video composes `source_key_path` and `tenant_scope.scope_path` rather than splitting those values itself — `storage_keys.shared_transcript` is the one that does, and it puts the audience above the video because the video path names the video and nothing else.

## Environment Variables

Configured via `.env` file in `backend/` directory (see `.env.example` at project root).

**Required:**
- `OPENAI_API_KEY`
- `DATABASE_URL` (e.g., `postgresql+asyncpg://user:pass@localhost/regato`)
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` — for OAuth
- `SESSION_SECRET_KEY` — for Starlette SessionMiddleware
- `ADMIN_EMAIL` — user with this email is auto-promoted to admin

**Optional (with defaults):**
- `OPENAI_MODEL` (`gpt-5.4-nano`)
- `WHISPER_MODEL_SIZE` (`large-v3-turbo`), `WHISPER_DEVICE` (`cuda`), `WHISPER_COMPUTE_TYPE` (`int8`)
- `DATA_DIR` (`./data`), `UPLOAD_MAX_SIZE_MB` (`2048`)
- `HOST` (`0.0.0.0`), `PORT` (`8000`)
- `SESSION_MAX_AGE_DAYS` (`7`)
- `STORAGE_BACKEND` (`local` or `s3`), `S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_ENDPOINT_URL` (required for any non-AWS S3 backend, e.g., Garage or R2)
- `TTS_PROVIDER` (`openai`)
- `FFMPEG_HWACCEL` (`auto`) — `none` forces libx264, `cuda` forces h264_nvenc, `auto` detects NVENC at startup

## Pull request reviews

CodeRabbit reviews every pull request, alongside the `claude-review` check, the `Tests` workflow and the no-mistakes gate.

A green `claude-review` means the review ran, not that it found nothing - those look identical from the outside, which is why `.github/scripts/assert_review_ran.py` fails the job when a session ends with its own subagents still running.
The one case it stays quiet for is a pull request that edits `.github/workflows/claude-code-review.yml`: the action refuses to run when that file differs from master, so a change to the review cannot be exercised on the pull request that makes it.
Expect that skip, and land review changes on their own.

Address every review comment before merging, and reply to each one saying what was done.
A reply is not optional even when the finding is declined: say why, so the reasoning lives on the pull request rather than in a chat log nobody will find later.

**Read the replies to your replies before merging.**
CodeRabbit answers back, and its answer is often "still not fixed".
A finding is resolved when the reviewer says so or you have checked the resolved state yourself, not when you have changed something nearby and assumed it was enough.

Verify that a reply actually posted rather than trusting the command that sent it.
`gh api ... > /dev/null` hides a failure completely.
Count the replies on the pull request afterwards.

The same rule applies to any claim of "fixed": check the artefact, not something adjacent to it.
A passing suite does not prove a change is in the commit, and an echoed identifier does not prove an API call succeeded.

## Agent skills

### Issue tracker

Issues and PRDs live as GitHub issues in `sunggeunkim/regato`, managed via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Five canonical triage roles using default label strings (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `CONTEXT.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.
