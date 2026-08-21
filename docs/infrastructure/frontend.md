# Frontend

The frontend is a React single-page app, built with Vite and shipped inside an nginx container that also acts as the reverse proxy for the whole product.
Source lives in `frontend/`; the production image is `ghcr.io/sunggeunkim/regato-frontend`.

## Stack

- React 19 with React Router v7, an authenticated multi-page SPA.
- Vite for dev server and production build.
- Tailwind CSS v4 for styling.
- Vitest for tests (`npm test`); there is no jsdom and no testing library on purpose (see below).
- No lint or format scripts are configured.

Routes (from `App.jsx`'s `ROUTES` table): `/login`, `/pending`, `/` (dashboard), `/jobs/:jobId`, `/projects/:projectId`, `/clips` (library), `/ab-test/:jobIds`, `/tenants/new`, `/tenants/:tenantId`, `/admin`, `/profile`.

## The container

`frontend/Dockerfile` is a two-stage build.
Stage one runs `npm ci` and `npm run build` on `node:22-alpine`.
Stage two copies the resulting `dist/` into `nginx:alpine` along with `frontend/nginx.conf`, and publishes port 80.
The container holds no state and no secrets; it can be replaced at any time.

## nginx as the front door

`frontend/nginx.conf` is not just a static file server.
Every request the browser makes, including every API call, passes through it, so it decides three things for the whole product:

**Routing.**
`location /` serves the SPA with an `index.html` fallback so client-side routes work on refresh.
`location /api/` proxies to `http://backend:8000` (the compose service name) with the usual forwarding headers.
Proxy buffering and caching are off and read/send timeouts are 3600 s, because the progress channel is a Server-Sent Events stream that must deliver each event the moment it exists and can stay open for the length of a pipeline run.

**Compression.**
The `nginx` base image ships with gzip commented out, so a config that says nothing sends everything at full size, and nothing reports that anywhere.
This config turns gzip on and, crucially, sets `gzip_proxied any` so it also covers the proxied API responses, which is where most of the bytes are (a job's transcript is about 700 KB of JSON for an hour of speech).
Measured effect: the app shell drops from 452,988 bytes to 125,720 on first load, and a transcript from 700,966 to 115,438.
Two things are deliberately not compressed: video and images (already compressed, CPU spent for nothing) and `text/event-stream` (gzip buffers until it has a block's worth, which would hold progress events back).
One side effect to know: nginx weakens a strong `ETag` to `W/"..."` when it compresses a response; the backend's revalidation compares weakly, so the 304 path still works end to end.

**Static asset caching.**
`location /assets/` gets `Cache-Control: public, immutable` with a one-year expiry, which is safe because Vite content-hashes every asset filename.

`backend/tests/test_static_delivery.py` parses this config and pins all of it, taking the media types from the backend's own response classes.
It lives on the backend side because the config is the frontend's and the media types are the backend's, and neither half can check the pair alone.

## Architecture decisions that matter operationally

**Code splitting without `React.lazy`.**
`pageChunk.js` and `App.jsx`'s `ROUTES` table split each page and the 36 KB clip editor into their own chunks.
`React.lazy` is deliberately not used: a lazy component suspends and holds its fallback for a fixed ~300 ms even when the module has already arrived.
Instead `preloadPageFor` starts downloading the page a URL names alongside the auth check.
`codeSplitting.test.js` guards the module graph itself, because one stray static import silently puts every page back in the first bundle with no error anywhere.

**One fetch shared across a page.**
Several patterns exist to stop a twenty-clip page turning into dozens of simultaneous authenticated requests:
`ClipVersionsContext` fetches all clips' saved versions in one request; `clipEditorData.js` memoises the job transcript per job so twenty editor opens share one 700 KB download; scene thumbnails use `loading="lazy"` so a 400-scene grid makes ~40 requests instead of 400.

**Logic kept out of components.**
Pure modules like `clipSegments.js` (source-time vs clip-time arithmetic), `clipPreview.js` (which of a clip's three videos a card plays), `transcriptRows.js` and `jobStatus.js` hold the decisions, so they can be tested without a DOM.
Presentational components take everything as props and are tested by rendering to markup with `react-dom/server`'s `renderToStaticMarkup` (`SceneGrid.test.jsx` is the pattern).
Prefer splitting a component this way over adding a browser test environment.

## Dev vs production

In development, `npm run dev` serves on :5173 and Vite proxies `/api` to the backend on :8000; nginx is not involved.
In production, the browser talks only to nginx on :80 (behind the Cloudflare Tunnel; see [networking.md](networking.md)).
That difference is why compression and SSE buffering behavior can only be verified against the real nginx config, which is exactly what `test_static_delivery.py` does.
