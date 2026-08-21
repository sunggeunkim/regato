# Development and testing

The development environment deliberately needs none of the production infrastructure: no Docker, no Postgres, no object store, no GPU.
The substitutions that make that possible are part of the architecture, not conveniences, and each has rules.

## Running locally

```bash
# backend (from backend/)
uv sync
uv run uvicorn app.main:app --reload        # :8000

# frontend (from frontend/)
npm install
npm run dev                                  # :5173, proxies /api to :8000
```

`ffmpeg` must be installed system-wide (`sudo apt install ffmpeg`); every video operation shells out to it.
Configuration comes from `backend/.env` (template: `.env.example` at the repo root).
The substitutions:

- **Storage**: `STORAGE_BACKEND=local` makes every object-store operation a no-op; files live at their canonical paths under `DATA_DIR` and routes serve them with `FileResponse`.
- **Database**: `DATABASE_URL` can point at any Postgres, including the shared TrueNAS instance with a dev database; pool options are ignored on SQLite only.
- **GPU**: `WHISPER_DEVICE=cuda` falls back to CPU automatically if no GPU is present; a dev box without CUDA still transcribes, slowly.
- `docker-compose.yml` at the repo root builds and runs the same two-container stack locally for testing the production shape (local builds instead of GHCR images, no GPU reservation).

## The backend test suite

```bash
cd backend
uv run pytest tests/ -v
```

Run it after every feature or fix; a red test is never left for later.

**SQLite in-memory, not Postgres.**
`conftest.py` overrides `DATABASE_URL` and the `get_db` dependency.
The in-memory database is served through one shared connection (`StaticPool`), which has a real consequence: two concurrent pipeline runs share a transaction, and the first session to close rolls back the other's uncommitted writes.
Tests that start more than one pipeline and read the database back must use the `runs_db` fixture (a per-test SQLite file, ~0.15 s cost) instead of `db`; tests whose jobs are minted by a route must stay on the suite database and assert only on what the fakes were asked for.

**Key fixtures** (all in `conftest.py`):
- `setup_db` (autouse) creates and drops all tables around each test.
- `admin_user` / `approved_user` / `pending_user`, and matching pre-authenticated `httpx.AsyncClient`s (`admin_client`, `user_client`, `pending_client`, `anon_client`).
- `_no_stray_pipelines` (autouse) replaces `pipeline.run_pipeline` with a no-op so route tests cannot silently start real downloads; a test that wants a real run marks itself `@pytest.mark.real_pipeline` and stubs the stages itself.

**Rules that keep the suite honest:**
- Never load real Whisper models or run real transcription; mock at the `WhisperModel` seam.
- Stubs must demand what the real tool demands (pipeline stage stubs assert their input video exists, the way ffmpeg would), or they pass code the real tool rejects.
- Real ffmpeg is used where the encode itself is the subject (faststart box order, concat behavior, thumbnails); CI installs it for this reason.
- All async tests need `@pytest.mark.asyncio`.

**Guard tests are load-bearing infrastructure.**
A large share of the suite pins architectural properties rather than features, usually by walking the AST of the route modules or the frontend source: every URL the frontend builds has a backend route (`test_frontend_api_paths.py`), every backend route has a caller (`test_backend_api_reach.py`), no storage or JSON I/O on the event loop, no over-reading from restricted row shapes, streaming handlers release their DB session, the nginx config compresses what the backend serves.
When one of these fails, it is telling you a seam was bypassed; fix the code, not the test.

## The frontend test suite

```bash
cd frontend
npm test          # Vitest; npm run test:watch to watch
```

There is no jsdom and no testing library, deliberately.
Logic lives in pure modules (`clipSegments.js`, `clipPreview.js`, `transcriptRows.js`, ...) tested directly, and presentational components take everything as props and are rendered to markup with `react-dom/server`'s `renderToStaticMarkup` (`SceneGrid.test.jsx` is the pattern).
Prefer splitting a component's presentational half over adding a browser environment.
`codeSplitting.test.js` guards the import graph so no page silently rejoins the first bundle.

## CI parity

The same suites run in `.github/workflows/tests.yml` on every PR, and `deploy.yml` calls that workflow before building, so nothing reaches production without a green run (see [cicd.md](cicd.md)).
CI uses Python 3.11 to match the production image, and installs ffmpeg because the runner image ships none.
