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
- `database.py` — Async SQLAlchemy engine, `AsyncSessionLocal`, `Base`, `get_db` dependency, and `get_session_maker` (the session factory as a dependency, for background tasks that outlive the request).
It also owns how many database connections this process keeps, as `pool_options`.
A page of this app is not one request, it is a fan-out: a job page draws a card per clip and every card fetches its own poster, so twenty authenticated requests arrive in the same instant and each needs a connection for the length of its session lookup.
SQLAlchemy's pool holds five by default, and a request that finds it empty opens a connection of its own - an *overflow* connection, which is closed again the moment it is handed back, so the next page view opens it all over again.
That handshake is 30.7 ms against the 0.75 ms access check the request came to make.
Measured end to end through the app against PostgreSQL 16, one job page's twenty concurrent clip-file requests took 342.5 ms with the default five and 59.1 ms with a pool wide enough to hold them, and twelve such page views opened 134 new connections against 19 - the 19 being the pool filling once.
So the number to pick is the width of the fan-out (`PAGE_FANOUT`, and `DB_POOL_SIZE` defaults to it), not the average number of requests in flight; `DB_MAX_OVERFLOW` is headroom above that rather than the thing doing the work, and the pipeline draws on the same pool for its own hundred-odd writes per run.
SQLite gets none either. A memory database's pool raises if handed one, which matters because the test suite runs on exactly that; a file-backed one would accept them and then hold the whole pool open against a local file for nothing.
`backend/tests/test_db_pool.py` pins the width covering the fan-out, a Postgres engine really being built that wide, the five it replaces being narrower than a page, SQLite being left alone, and the app's own engine coming out of the same rule
- `db_models.py` — All ORM models: `Tenant`, `TenantMembership`, `User`, `Session`, `Project`, `JobRecord`, `ClipRecord`, `TranscriptRecord`, `Tag`, and more.
It also owns the rule that every foreign-key column is indexed, as `index_foreign_keys`, applied to the metadata once at the bottom of the module.
PostgreSQL indexes a primary key and a unique constraint and nothing else - a foreign key gets none - and this schema had exactly one index on it, on `jobs.source_key`.
That left every parent-to-children read as a scan of the whole child table: the job list's `COUNT` of a job's clips, run once per job on the page; the job page's clips and their exports; and every `ON DELETE CASCADE`, which has to find the referencing rows before it can remove them.
Measured on PostgreSQL 16 with 2,000 jobs, 20,000 clips and 80,000 exports: a 20-job dashboard page 13.1 ms against 4.3 ms, a job's own page 21.1 ms against 7.5 ms, and deleting one job 70.4 ms against 1.5 ms.
The rule is applied to the metadata rather than written out column by column because the gap it closes is one nobody notices - a table added later would arrive with the same hole and no reviewer would think to ask - and it skips a column that already leads a primary key or a unique constraint (`tenant_memberships.tenant_id`, `job_tags.job_id`, `tags.user_id`), where a second index would only cost writes.
`jobs.created_at` is indexed on its own account, because it is what every job list is ordered by.
`backend/tests/test_schema_indexes.py` pins that no foreign key is left unindexed, that none duplicates one that already leads, that the planner really answers the hot queries with an index rather than a scan, and that startup builds them on a database that already has the tables
- `models.py` — Pydantic request/response models
- `job_repository.py`, `clip_repository.py`, `project_repository.py`, `tenant_repository.py`, `transcript_repository.py` — Aggregate persistence modules. Async query/mutation functions that flush; callers own the transaction boundary (`db.commit()`). Scoped reads compose the tenant-scope seam.
- `tenant_scope.py` — The one home for tenant visibility + access rules. Query predicates (`visible_jobs`, `library_clips`, `visible_projects`, `visible_transcripts`) return SQLAlchemy boolean expressions for `.where(...)`; access grants (`can_read_project`, `can_write_project`, `can_read_job`) are pure decisions given a tenant role (async DB wrappers live in `auth.py` and delegate here). It also owns the *scope* vocabulary a stored transcript is filed under - `transcript_scope` decides it, `scope_path` turns it into a path component - because a second home for tenant visibility is how two of them end up disagreeing.
- `auth.py` — Google OAuth via Authlib, session-based auth, dependency functions (`get_current_user`, `require_approved`, `require_admin`).
`get_current_user` is the most-executed query in the app - every authenticated endpoint depends on it, so it runs before the handler does anything on every clip download, every range request a video player makes and every cell in the scene picker's grid.
It answers in *one* statement: a session's whole reason to exist is to name a user, so the join belongs in the database rather than as a second round trip on the id the first lookup returned.
The join is an outer one so the two failures stay distinguishable - no row means no live session under that cookie, a row with no user means the session outlived the account it names - and only the session's id is selected beside the user, because nothing reads the rest of the session row.
Measured on real PostgreSQL 16, 1.170 ms per check against 0.808 ms.
`backend/tests/test_auth_query_shape.py` pins the one statement, that it reads both tables, the three refusals, and that the user handed back is a live ORM object a handler can still write to (switching workspace writes `user.active_tenant_id`).
- `seed.py` — On startup, promotes `ADMIN_EMAIL` user to admin role
- `event_bus.py` — In-process asyncio pub/sub for SSE progress events
- `worker.py` — `ThreadPoolExecutor` wrapper (`run_in_thread`) for CPU-bound work, plus `run_transcription_in_thread`, which claims an asyncio GPU lock *before* asking for a thread so a job waiting its turn to transcribe holds no pool slot. Optional `on_queued`/`on_started` callbacks let a caller tell the two apart: `on_queued` fires only when the GPU is already busy, `on_started` when the lock is actually acquired

**Routes** (`backend/app/routes/`): All under `/api`. Major routers: `auth`, `admin`, `jobs`, `clips`, `clip_library`, `projects`, `prompts`, `tags`, `tenants`, `templates`, `audio`, `overlays`, `watermarks`, `social`, `tts`, `notifications`, `health`.

**Services** (`backend/app/services/`): Stateless functions, each wrapping one pipeline stage:
- `pipeline.py` — Orchestrator: a fold over `Stage` objects, each carrying the dual emit-to-`event_bus` + save-to-job-record pattern. Every mode - standard, story and manual - shares one per-clip path: each builds `ClipSource` instances carrying 1 or N segments, and nothing downstream branches on the mode. External surface (don't change without updating `routes/jobs.py`): `run_pipeline(job_id, source, deps=...)` (launched as `asyncio.create_task`), `request_cancel(job_id)`, `is_cancel_pending(job_id)`, `claim_pipeline(job_id)`, `release_pipeline(job_id)`, `is_pipeline_running(job_id)`, `running_pipeline(job_id)`, `JobCancelledError`. Every route that launches a pipeline takes the session factory as a request dependency (`get_session_maker`) and passes it in through `deps`, because the pipeline outlives the request and opens its own sessions - reaching for the module-level factory instead would point a background run at a different database than the request used. `pipeline.py` also owns the in-process set of jobs with a run actually in flight: a caller claims a job before starting a pipeline and the run holds that claim until it ends, however it ends. A job's status cannot answer "is this running?", because a run stranded by a restart sits in a live status with nothing behind it, and retry has to stay open to those to rescue them.
  Its transcribe stage tries three things in order - this job's own transcript, a stored transcript of the same video by the same model, then Whisper - and files a fresh one the moment transcription succeeds rather than at the end of the run, so a job cancelled or failed later still keeps the expensive part. The job's own transcript comes first because it is the only one that can carry corrections a user made. A job carrying `force_transcribe` skips both reuse steps and replaces the stored entry with what it produces, which is the escape hatch for a stored transcript that is wrong in a way the store cannot detect; see CONTEXT.md.
- `pipeline_runner.py` — Stage-execution primitives shared by the pipeline: `Stage` protocol, `run_stages` (with cancellation checks), `ProgressReporter`, and `JobCancelledError`. `run_stages` is the one place every stage passes through, so it is also the timing seam: it times each stage and reports the duration through an awaited `on_stage_finished(name, seconds)` callback, fired in a `finally` so a stage that raises is still timed. `pipeline.py` uses that callback to write the job's `stage_timings` as each stage ends.
- `clip_renderer.py` — The Clip-rendering module: the single home for turning source time ranges into a captioned, platform-exported clip (extract → crop → optional caption → optional multi-segment merge → optional audio mix → optional intro/outro overlays → export per platform → export records). Owns threading and storage-key construction; callers supply an optional `on_step` progress hook and persist the returned export records. Used by both `pipeline.py` and the clip-editing route handlers. Every render writes one uncaptioned video for the whole clip - `{name}_cropped.mp4`, stitched from the per-segment crops when there is more than one segment - and reports it as `RenderResult.edit_base`. Callers store that name on the clip (`ClipRecord.edit_base_filename`), because the endpoints that re-encode a clip later have to start from the file the render actually wrote rather than a name guessed from the clip's segment count; see ADR 0004. A render also clears its clip's intermediates from the previous render first, so a clip re-rendered into fewer segments leaves nothing behind for a later step to mistake for part of it. A render writes three files for the clip under fixed names, and they are three different things: `{name}_cropped.mp4` is the edit base (no captions, no decoration), `{name}_captioned.mp4` is the clip's body (captioned, still undecorated - what a compilation stitches), and `{name}_preview.mp4` is the finished clip (body plus music and intro/outro), which is what `preview_url` points at. The preview is taken at the *end* of the render because it is the only version of a clip most people watch, and one that silently omits the music track they just added reads as a failed mix; it is a separate file from the body because a compilation built from decorated clips would play the intro once per clip. See ADR 0006. It is *encoded* rather than copied, through `exporter.render_preview` and `PREVIEW_PRESET`: every other file a render writes is a master held at a quality target with no bitrate ceiling, because something downstream re-encodes it, whereas the preview is the one file nothing re-encodes and so the only one whose bits per second a browser has to keep up with in real time. Copying the master handed the player a ~31 Mbit/s file where the platform export of the same footage fits in ~4, and playback stuttered waiting on the download. See ADR 0007.
- `source_cache.py` — What identifies "the same video". `digest_file` hashes an assembled upload once, at the moment it becomes a job, because a `SourceDigest` holds a live hashlib object and so cannot carry a half-finished digest between the requests a chunked upload arrives in; see ADR 0008. `source_key_for_url` turns a YouTube link into `youtube:{video_id}`, normalising away short links, timestamps, playlists and share tracking, and returns `None` for anything it cannot identify. `SourceDigest` builds `sha256:{hex}` for an upload from the chunks as they stream past, because re-reading a multi-gigabyte file to hash it later would cost more than the reuse it enables. Every path that creates a job from a video sets `JobRecord.source_key` from one of the two; a job with no key (including every job created before the column existed, and a clip-merge job, which is about no single video) means "unknown video" and takes part in nothing keyed on the video. `source_key_path` is the one sanctioned way to turn a key into a path component - `youtube/{id}`, `sha256/{hex}` - so anything stored per video composes it instead of splitting the key itself; the colon stays in the stored key but never reaches a filename or an object key. See `docs/adr/0005-a-source-key-names-the-video-behind-a-job.md`.
- `upload_session.py` — A video on its way to the server, before any job exists for it. A whole video cannot cross the public site in one request - Cloudflare refuses a body over 100 MB at its own edge, answers the browser itself, and hangs up, so the bytes never reach anything that could log them. The browser sends the file in chunks and they are appended to one staged file at `data_dir/uploads/{id}.part`; when it is whole it is *claimed* into a job, which hashes it, renames it into the job's directory and removes the session. Two design points that are load-bearing and easy to undo by accident: the staged file's own size *is* the received offset, so that fact has one copy and cannot drift from the bytes (and a process killed mid-chunk leaves a file whose size is honestly whatever landed, which is what resuming needs); and claiming *deletes* the row, so "already used" and "never existed" are one answer. A misplaced chunk is answered `409` carrying the offset the upload really reached, which is the whole idempotency story - a client whose answer went missing resends, learns the bytes landed, and carries on. Chunks are written with `os.pwrite` in a thread, never on the loop. See ADR 0008.
- `transcript_cache.py` — Reusing a transcript across jobs about the same video. A stored transcript is identified by `(source_key, model_size, scope)` and always holds raw, unmodified Whisper output for that model - a user's corrections belong to the job they edited and are never written here. `identity_for` returns `None` for a job whose video we cannot name, and such a job neither reads nor writes an entry. `fetch` deletes a row whose transcript has gone missing or will not parse and reads as a miss; `store` writes the object before the row and absorbs a conflicting concurrent insert. Nothing in the module raises: a cache is an optimisation, and a broken one degrades to the uncached path. See ADR 0006.
- `downloader.py` — `yt-dlp` Python API. Passes `noplaylist`, so a watch link carrying `list=` fetches the one video it names rather than the playlist's first entry. The source key is read from `v=`, so without this the job — and the transcript filed under that key and reused by every later job about that video — would be named after a video the bytes are not of.
- `transcriber.py` — `ffmpeg` audio extraction → `faster-whisper` with word-level timestamps (model is a cached singleton). `active_runtime()` reports the device and compute type actually in use, which is not always the configured pair: the model falls back to CPU when the GPU is unavailable, and a stored transcript records what really ran.
- `analyzer.py` — OpenAI structured outputs (`beta.chat.completions.parse`) with `AnalysisResponse` Pydantic model
- `extractor.py` — `ffmpeg` subprocess for frame-accurate clip cutting
- `cropper.py` — OpenCV Haar cascade face detection (sampled every 30th frame) → `ffmpeg` crop+scale to 1080x1920
- `captioner.py` — Generates ASS subtitle file with `\kf` karaoke tags → `ffmpeg` burn-in
- `exporter.py` — Platform-specific ffmpeg encoding presets (bitrate/audio/fps differ per platform)
- `storage.py` — Pluggable local/S3 storage behind a single `StorageBackend` protocol. Two adapters: `LocalStorageBackend` (no-op for upload/download/delete/delete_prefix, returns `None` from `stream()` so route handlers fall through to local file responses) and `S3StorageBackend` (boto3 with path-style addressing — works against AWS S3, Cloudflare R2, self-hosted Garage on TrueNAS, MinIO, or any S3-compatible store). Callers use `get_storage_backend()` to fetch a lazily-initialised singleton; object keys come from the `storage_keys` builder module rather than inline f-strings. A `FakeStorageBackend` in-memory adapter is provided for tests. The backend is currently configured for Garage on TrueNAS.
  The adapters' `upload`/`download` are blocking, so no coroutine may call them directly: `upload_in_thread`/`download_in_thread` are the async seam, and every transfer in the app goes through them - the pipeline's, the clip renderer's, the transcript cache's, and every route handler's. A transfer on the event loop stops the whole process for as long as the bytes take - no request served, no SSE stream answered, not even the pipeline's own progress events - and a source video is allowed to be two gigabytes. A route handler is a coroutine on that same loop, so `POST /api/jobs` storing an upload or `GET /api/jobs/{id}/download` pulling every export back has exactly the same effect as the pipeline doing it. `copy_in_thread` is the same rule for the local file copies, which are of whole videos too. It matches the name wherever it appears rather than only in the function position of a call, because handing the method somewhere else to be called later blocks the same thread when it runs, and that is the shape the route layer had before this change (`run_in_thread(get_storage_backend().download, key, path)`).
Removing is the same rule again, and it is the one that hid the longest, because a delete moves no bytes and so reads as free: `delete_in_thread` is still a round trip the whole process waits out, and `delete_prefix_in_thread` is not one request at all - it pages a listing of everything filed under the prefix and sends a batched delete per page, so what it costs is a property of the job rather than a constant.
A finished job is its source video, its transcript, a thumbnail per scene and seven objects per clip.
Measured against MinIO on loopback, deleting a 200-object job froze the loop for 78 ms and a batch delete of twenty clips - one prefix sweep each, serial - for 168 ms, with nothing else served in either; a store reached over a network is worse.
`rmtree_in_thread` is the local half of that: a job's directory holds every file every render of every clip wrote, and removing it is one system call per file.
They use `asyncio.to_thread` rather than `worker.run_in_thread`, because that pool has four slots and belongs to ffmpeg and Whisper; a network transfer parked in one of them would stall unrelated jobs' encoding. `backend/tests/test_storage_off_loop.py` pins that no transfer or removal runs on the loop thread, that the loop keeps ticking through a slow one, and - by walking the AST of every module under `app/` - that nothing outside `storage.py` names `upload`/`download`/`delete`/`delete_prefix` at all.
Two receivers are let through by name, because neither is a network call the loop waits on: `db.delete(...)`, which is the SQLAlchemy session's own removal, and `@router.delete(...)`, which is FastAPI's route decorator for the HTTP verb. Anything else naming `delete` is flagged and has to justify itself in that test. That allowlist is the guard's weak point and is worth knowing about: it keys on what a variable is *called*, so renaming the session parameter would turn the test red for no reason.
- `zip_stream.py` — Handing a zip archive to the client as it is built. `GET /api/jobs/{id}/download` bundles every export of every clip in a job, and those are videos: twenty clips exported to four platforms is eighty files and well over a gigabyte. That archive used to be assembled into a `BytesIO`, so the whole of it sat in the process's memory before the client received a byte, and two people downloading at once paid it twice. `stream_zip` writes into a sink that holds only what has not yet been yielded, so the peak is one chunk however large the archive is - measured on 200 MB of exports: 231 MB against 2.2 MB, and the first chunk arrives immediately instead of after the last file is read. The route feeds it an async generator that fetches each export from the object store just before it goes in, one file ahead of the client rather than all of them up front, and it settles the archive's contents from the ORM *before* returning, because the generator runs after the request's DB session is gone. Entries are stored rather than deflated (already-compressed H.264) and each chunk's read and CRC happen in a worker thread, for the same reason every storage transfer does. The sink deliberately offers neither `seek` nor `tell`: that is what makes `zipfile` record each entry's size and CRC in a data descriptor after its bytes instead of seeking back to patch the header, which is the whole trick. `tests/test_zip_stream.py` pins the memory ceiling, the laziness, the recorded sizes and CRCs, and that entries keep their modification time rather than defaulting to 1980
- Additional: `queue_manager.py`, `audio_mixer.py`, `tts.py`, `overlay.py`, `watermark.py`, `translator.py`, `scene_detector.py`, `caption_generator.py`, `subtitle_generator.py`, `merger.py`, `ffmpeg_utils.py`, `notifier.py`, `storage_keys.py`

### Frontend (`frontend/src/`)

React 19 + Vite + Tailwind v4 + React Router v7. Authenticated multi-page SPA.

- `contexts/AuthContext.jsx` — Global auth state, wraps app
- `jobStatus.js` — `statusLabel()`, the one place a stored job status is turned into text for a person, so a multi-word status like `waiting_for_gpu` never leaks underscores into the UI
- `api.js` — Fetch wrappers + `EventSource` subscription
- `hooks/useSSE.js` — React hook managing SSE connection state
- `clipSegments.js` — The arithmetic of a clip made from several ranges of the source video, kept out of the editor component so it can be tested on its own. Two timelines meet here and confusing them is the recurring bug in this area: *source time* is a position in the original video, *clip time* is a position in the rendered clip with the gaps taken out. A clip's duration is the sum of its ranges while its hull spans the gaps too, so for a multi-segment clip the two differ. Adding, removing, reordering and validating ranges live here as well, with the validation mirroring what the backend enforces so a user is told at the point of editing rather than by a failed save.
  `endCrossed`, `endParkedAt` and `nextPreviewStart` are the same idea applied to playing.
  The editor's player holds the whole source video, so nothing in it knows where the clip stops, and playback would otherwise run past the end unmarked - leaving somebody setting that end unable to hear whether the last word finishes inside the clip.
  `endCrossed` answers "did we just leave the clip?" of the interval between two animation frames rather than of an instant, because at 60 frames a second no exact moment is ever sampled, and refuses an interval too wide to have been played rather than mistaking a jump for playback.
  `endParkedAt` is how the video gets past an end once it has stopped there: the end under the playhead is asked for afresh every time playback starts, because an end *remembered* from the last stop stays skipped after the ranges have been edited into something else.
  See `docs/frontend-clip-editing.md`.

- `clipLink.js` — A *clip link*, `/jobs/:jobId/clips/:clipId`, names one clip of a job by its `id` (never its `index`, which shifts when clips are deleted or split). `pinLinkedClip` decides what the job page does with one: the linked clip is pinned above the job header and left out of the list below, while the list's count, "Select all" and the batch actions still cover it - which is why the job page, not `ClipList`, owns the clip selection. A link to a clip the job does not have - deleted, split, or cleared by a retry or re-run, both of which replace every clip with new ids - opens the job normally with a dismissible notice. `clipUrl` builds the full address that `CopyLinkButton` copies; `clipboard.js`'s `copyText` answers whether the copy worked rather than throwing, because a page not served over HTTPS has no `navigator.clipboard` and a refused permission rejects, and either way the button falls back to showing the link for copying by hand.
- `returnPath.js` — Where a signed-out person was headed when a protected page sent them to sign in. Google sign-in always lands back on `/`, so `ProtectedRoute` remembers the requested path in `sessionStorage` and `App` navigates there once an approved user has loaded, using it once. `isSafeReturnPath` accepts only a path inside the app - one leading `/`, no second one, no backslash, no whitespace or control character, all of which a browser can turn into `//other.site` - and the check runs where the path is *read*, because anything on the origin can write to that storage.

**Routes** (from `App.jsx`): `/login`, `/pending`, `/` (dashboard), `/jobs/:jobId`, `/jobs/:jobId/clips/:clipId` (the same page with that clip pinned), `/projects/:projectId`, `/clips` (library), `/ab-test/:jobIds`, `/tenants/new`, `/tenants/:tenantId`, `/admin`, `/profile`

`frontend/nginx.conf` is the web server the built app is shipped behind, and it is also the reverse proxy every API request goes through - so it decides how big *everything* the browser receives is.
Almost all of that is text: the app bundle, the stylesheet and every JSON answer the API gives, of which the largest is a job's transcript at about 700 KB for an hour of speech.
The `nginx` image this is built on ships its own `nginx.conf` with `gzip` commented out, so a server config that says nothing about compression sends all of it at full size, and nothing anywhere reports that - a response is simply as long as the thing it carries.
Measured against `nginx:alpine` serving the real `dist` and proxying a 700 KB transcript: the app shell (`index.html` plus the JS and CSS bundles) is 452,988 bytes on a first load against 125,720, and the transcript 700,966 bytes against 115,438.
`gzip_proxied any` is what extends it past the static files to the API, which is where most of those bytes are - `any` rather than one of nginx's conditional values, which compress only responses carrying particular upstream headers, and a job transcript carries none of them. Every gzip directive sits at `server` scope, because a `location` inherits nothing from a sibling `location`: one shut inside the static block would leave every proxied answer uncompressed while reading, flattened, exactly like the config that works.
Two things are deliberately left out of `gzip_types`.
Video, images and the export zip are already compressed, so compressing them again spends CPU and saves nothing.
`text/event-stream` is the progress channel: gzip holds bytes back until it has a block worth sending, which is exactly what a stream of one small event at a time must not do - verified by timing the events out of a stand-in SSE endpoint through both configs, 300 ms apart either way.
One interaction is worth knowing for later: nginx weakens a strong `ETag` to `W/"..."` when it compresses a response, so any conditional-request handling added on top of this has to compare validators weakly.
`backend/tests/test_static_delivery.py` parses the config and pins all of it, taking the media types from `JSONResponse` and `EventSourceResponse` rather than from strings typed into the test; it lives on the backend side for the same reason `test_frontend_api_paths.py` does - the config is the frontend's and the media types are the backend's, and neither half can check it alone.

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
- **Every MP4 that can be served must be faststart**: pass `FASTSTART_ARGS` from `services/ffmpeg_utils.py` on any ffmpeg command whose output a browser can reach, including stream copies. That means the preview (`{name}_preview.mp4`, encoded by `exporter.render_preview` rather than inherited from whichever stage ran last), the clip's body - whichever stage's output ends up as `{name}_captioned.mp4` (cropper, captioner or merger) - the per-platform exports, and any file that can *become* one of those, such as `overlay`'s `main_prepared`, which is renamed to the output when there is nothing to concatenate. With the moov atom after mdat a browser cannot report the duration until it has downloaded the whole file, so a long clip shows as 0:00. `backend/tests/test_faststart.py` pins the box order per stage with real ffmpeg. Purely internal intermediates that are always deleted - `overlay`'s prepared intro/outro segments, which exist only as concat inputs - do not need it; adding it there costs a full extra pass over a file nothing plays.
- **Whisper model is a module-level singleton** in `transcriber.py` — loaded once on first use.
- **Pluggable S3-compatible storage**: `services/storage.py` exposes a single `StorageBackend` protocol with `LocalStorageBackend` and `S3StorageBackend` adapters, configured via `STORAGE_BACKEND`. Production currently points at a Garage instance on TrueNAS; the same code path works against Cloudflare R2 or AWS S3. When `s3` is enabled, the pipeline uploads persistent files (source videos, transcripts, final exports, project assets) after each stage; in `local` mode all storage operations are no-ops because files already live at their canonical `data_dir` paths. Routes serve `stream()` results directly when remote returns a `StreamingResponse`, falling back to local `FileResponse` when it returns `None`. An upload names the object's MIME type from its key via `content_type_for`, because boto3 sends none unless asked and every stored video was coming back out labelled `binary/octet-stream`; `stream()` treats that label as no answer and re-derives the type from the key, so objects stored before this still serve as video without a re-upload. Only passive media types (video/audio/image, minus SVG) are ever named - some keys embed a user-chosen filename, these objects serve on the app's own origin, and a type a browser executes script from (`text/html`, `image/svg+xml`) would be stored XSS - so anything else answers as the download-only default, and streamed responses carry `X-Content-Type-Options: nosniff`. Object keys are constructed via `services/storage_keys.py` builders (e.g., `storage_keys.job_source(job_id)` → `jobs/{job_id}/source.mp4`) so the path layout is one-edit changeable. A builder that files something per video composes `source_key_path` and `tenant_scope.scope_path` rather than splitting those values itself — `storage_keys.shared_transcript` is the one that does, and it puts the audience above the video because the video path names the video and nothing else.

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
- `DB_POOL_SIZE` (`20`), `DB_MAX_OVERFLOW` (`10`) — connections kept open, and burst headroom above that; ignored on SQLite
- `STORAGE_BACKEND` (`local` or `s3`), `S3_BUCKET`, `S3_REGION`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_ENDPOINT_URL` (required for any non-AWS S3 backend, e.g., Garage or R2)
- `TTS_PROVIDER` (`openai`)
- `FFMPEG_HWACCEL` (`auto`) — `none` forces libx264, `cuda` forces h264_nvenc, `auto` detects NVENC at startup

## Pull request reviews

CodeRabbit reviews every pull request, alongside the `Tests` workflow and the no-mistakes gate.

The `claude-review` workflow is disabled: there is no Claude Code subscription, so the OAuth token 403s and the check would go red without reviewing. The workflow files and `.github/scripts/assert_review_ran.py` are kept so the review can be switched back on when `CLAUDE_CODE_OAUTH_TOKEN` is live again.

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
