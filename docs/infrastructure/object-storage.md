# Object storage

All media bytes (source videos, transcripts, rendered clips, exports, posters, scene thumbnails, project assets) live in an S3-compatible object store.
Production points at a self-hosted [Garage](https://garagehq.deuxfleurs.fr/) instance on TrueNAS; the code is endpoint-agnostic and previously ran against Cloudflare R2.

## Where it runs

- Host: TrueNAS at `192.168.68.205`, Garage's S3 API exposed on NodePort `30188` (the TrueNAS k8s NodePort range, not Garage's default 3900).
- Bucket: `regamoment`, kept from the R2 days so already-written keys stayed valid with no database rewrites.
- Access: a per-app key (`regato-app`) scoped to this bucket only; studyguide (which shares the Garage instance) has its own key.
- Credentials live in the LXC's `.env` (`S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_ENDPOINT_URL`) and locally in `/home/sukim/regato/garage_keys.txt`; neither is committed.
- Migration recipe and rationale: `MIGRATE_R2_TO_GARAGE.md` at the repo root.

Two client-side details Garage forced, both already in the code:

- **Path-style addressing.** boto3 is configured with `addressing_style: path`, because virtual-hosted style needs DNS for `<bucket>.<host>`, which a raw LAN IP does not have. Harmless on AWS and R2.
- **The backend proxies all media bytes.** The store's LAN IP is not reachable from the internet and would be mixed content under the HTTPS site anyway, so there are no presigned URLs. Every media response streams store-to-backend-to-browser, forwarding HTTP `Range` so video seeking works.

## The storage seam

`backend/app/services/storage.py` is the only module allowed to touch the store, enforced by an AST-walking test (`test_storage_off_loop.py`) that fails any other module naming the raw operations.

- A `StorageBackend` protocol with two adapters: `S3StorageBackend` (boto3, works against Garage, R2, AWS S3, MinIO) and `LocalStorageBackend`, whose transfer operations are no-ops because in local mode the file at its canonical path already is the object. Tests use an in-memory `FakeStorageBackend`.
- `get_storage_backend()` returns a lazily-initialised singleton, selected by `STORAGE_BACKEND` (`local` or `s3`).
- Every operation has an async `*_in_thread` wrapper, because the adapters block and a transfer on the event loop stops the entire process, including all other requests and the pipeline's progress events. These use `asyncio.to_thread`, never the four-slot CPU pool, which belongs to ffmpeg and Whisper.
- The operation set is deliberately complete: upload, download (single `GET`, no multi-part ranged fetches, atomic rename into place), `stream` (hands the store's response through, forwarding `Range` and `If-None-Match` so the store itself answers 304s), `head` (existence without bytes), and the deletes, including prefix sweeps batched per parent so removing twenty clips costs two store round trips rather than forty.

## Key layout

Object keys are built exclusively by `services/storage_keys.py`, never inline f-strings, so the layout is one-edit changeable.
The shape:

- `jobs/{job_id}/source.mp4` — the job's source video.
- `jobs/{job_id}/clips/...` — every file every render of that job's clips wrote (video bodies, edit bases, previews, posters, subtitles, exports).
- `jobs/{job_id}/scenes/...` — scene thumbnails.
- `projects/{project_id}/...` — audio tracks, overlays, watermarks.
- Shared transcripts are filed per audience and per video: the builder composes `tenant_scope.scope_path` (who may read it) above `source_key_path` (which video it is: `youtube/{id}` or `sha256/{hex}`), with the model size in the name.

Because every clip file sits under its job's prefix, bulk deletes are prefix sweeps per job, and deleting a job's directory locally is one `rmtree`.

## When things are written

In `s3` mode the pipeline uploads persistent artifacts as each stage completes (source after download, transcript the moment transcription succeeds, exports after render), so a job cancelled late still keeps the expensive parts.
In `local` mode all uploads are no-ops.
Route handlers serve `stream()` results when the backend is remote and fall back to local `FileResponse`s when it returns `None`, with both paths sharing one HTTP caching story (`http_cache.py`): `Cache-Control: private, no-cache` plus an ETag, so browsers revalidate and unchanged files are empty 304s instead of re-sent bodies.

## Operational notes

- Garage is shared infrastructure with studyguide; it was installed for that project first. Treat capacity and upgrades as shared concerns.
- R2 remains a viable fallback: change `S3_ENDPOINT_URL`, region and keys, and the same code path works. No egress fees on LAN is the main reason Garage won.
- The store is on the same LAN as the app, so bytes cross twice per media request (store to app, app to browser); the 304 revalidation path exists precisely to make the second and later views free.
- MinIO on loopback is what the performance numbers in `CLAUDE.md` were measured against; Garage over the LAN is strictly slower per round trip, which makes the round-trip-counting work matter more, not less.
