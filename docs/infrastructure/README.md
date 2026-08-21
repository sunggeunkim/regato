# RegaMoment infrastructure

This folder describes every piece of infrastructure the app runs on, how the pieces talk to each other, and how code gets from a laptop to production.
This page is the map; each component has its own detailed page, listed at the bottom.

## The big picture

RegaMoment takes a long video, transcribes it with Whisper, asks OpenAI which parts would make good short clips, and renders those clips with ffmpeg.
Everything runs on home infrastructure: one Proxmox server runs the app, one TrueNAS server holds all the state, and Cloudflare carries public traffic in.

```
                         Internet
                            |
                   Cloudflare Tunnel  (regamoment.com, TLS ends here)
                            |
        Proxmox host "home" (192.168.68.201)
        +---------------------------------------------------+
        |  CT 210  cloudflared connector                     |
        |     |  http://192.168.68.208:80                    |
        |  CT 208  "regato"  (192.168.68.208)                |
        |    Docker Compose at /opt/regato                   |
        |    +--------------------+  +--------------------+  |
        |    | nginx container    |->| backend container  |  |
        |    | static SPA + proxy |  | FastAPI + pipeline |  |
        |    +--------------------+  +---------|----------+  |
        |  GTX 1050 Ti (bind-mounted into CT 208, shared     |
        |  with studyguide CT 209)              |            |
        +---------------------------------------|-----------+
                                                |
        TrueNAS (192.168.68.205)                |         External
        +-----------------------------+         |         +------------------+
        | Postgres app  :5432         |<--------+-------->| OpenAI API       |
        | Garage S3 app :30188        |<--------+         | YouTube (yt-dlp) |
        |   bucket "regamoment"       |                   +------------------+
        +-----------------------------+
```

## How the pieces fit

The app is two containers built from the two halves of this repo.
The nginx container serves the built React SPA and reverse-proxies every `/api` request to the backend container.
The backend container is one FastAPI process that serves the API, runs Google OAuth sessions, and runs the whole video pipeline as background asyncio tasks in the same process.
There is no Celery and no separate worker fleet; scaling means scaling the one box, not adding replicas.

All durable state sits on TrueNAS: a shared Postgres instance for records and a Garage S3-compatible object store for media.
The app containers are disposable and can be recreated from images at any time.

Code reaches production only through GitHub Actions: tests gate a build, images go to GHCR, and a deploy job SSHes into the LXC over Tailscale and pulls the new images.
Nothing is built or edited on the production host by hand.

## Component pages

| Page | Covers |
|---|---|
| [frontend.md](frontend.md) | The React SPA, the nginx container, compression, caching, code splitting |
| [backend.md](backend.md) | The FastAPI process, the pipeline, the threading model, auth, SSE |
| [database.md](database.md) | Postgres on TrueNAS, connection pooling, startup schema migration, indexing |
| [object-storage.md](object-storage.md) | Garage on TrueNAS, the storage seam, key layout, byte streaming |
| [gpu-transcription.md](gpu-transcription.md) | The GPU, Whisper, the transcript cache, known failure modes |
| [production-host.md](production-host.md) | The Proxmox LXC, the compose stack, volumes, day-2 operations |
| [networking.md](networking.md) | Cloudflare Tunnel, the nginx proxy hop, Tailscale, what listens where |
| [cicd.md](cicd.md) | The GitHub Actions workflows, images and tags, deploy and rollback |
| [external-services.md](external-services.md) | OpenAI, YouTube/yt-dlp, Google OAuth, Cloudflare, GitHub, Tailscale |
| [development-testing.md](development-testing.md) | The local dev setup and how the test suite mirrors production |

## Known constraints and sharp edges

- One backend process. The event bus, the GPU lock, the pipeline registry and the single-flight download and transcription caches are all in-process, so running two backend replicas would break their guarantees.
- 4 GB of VRAM shared with another app (studyguide, CT 209). Two concurrent transcriptions across the two apps can run out of memory.
- The Whisper GPU depends on host-side driver setup that lives outside this repo (Proxmox host device nodes and kernel modules); see [gpu-transcription.md](gpu-transcription.md).
- Postgres and Garage share TrueNAS; that machine is the single point of failure for all state. ZFS snapshots are the recovery path.
- `docs/gpu-setup.md` is written for WSL2 and is stale for production; use `DEPLOY_TO_PROXMOX_LXC.md` instead.
