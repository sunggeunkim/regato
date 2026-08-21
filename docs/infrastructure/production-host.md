# Production host

Production is one Proxmox LXC container running a two-service Docker Compose stack.
There is deliberately no orchestration beyond that: no Kubernetes, no swarm, no self-hosted CI runner on the box.

## The container

- **CT 208**, hostname `regato`, IP `192.168.68.208`, on the Proxmox host **`home`** (`root@192.168.68.201`).
- Privileged Debian 12 LXC with `nesting=1`, because Docker-in-LXC needs it.
- Resources: 4 vCPU, 8 GB RAM, 128 GB thin-provisioned disk.
- Migrated from the `ai` Proxmox host on 2026-07-05; the old CT 225 there is stopped but kept as a rollback copy.
- SSH: `deploy@192.168.68.208` on the LAN, or `deploy@regato.tailae83a9.ts.net` over Tailscale (the latter is what CI uses; it is the `LXC_HOST` GitHub secret).
- The `deploy` user is in the `docker` group and has **no sudo**. Host-root work happens on the Proxmox host via `pct enter 208`.
- Full build-out recipe (from scratch or from the CT 999 GPU template): `DEPLOY_TO_PROXMOX_LXC.md`.

## The compose stack

Everything lives at `/opt/regato`, owned by `deploy`:

- `docker-compose.prod.yml` — synced by CI on every deploy.
- `.env` — created once by hand, never touched by CI; holds every secret the app needs (see [backend.md](backend.md)).

Two services:

**`backend`** (`ghcr.io/sunggeunkim/regato-backend`)
- FastAPI on :8000, not published to the host; only nginx reaches it on the compose network.
- GPU reserved via the nvidia driver with `gpu` and `video` capabilities.
- `LD_LIBRARY_PATH` pinned to the venv's bundled cuBLAS/cuDNN (see [gpu-transcription.md](gpu-transcription.md)).
- Health check: `curl -f http://localhost:8000/api/health` every 10 s.
- Volumes: `appdata` at `/app/data` (working files: sources, renders in progress; durable copies go to the object store) and `whisper_cache` at `/root/.cache/huggingface` (the Whisper model download).

**`nginx`** (`ghcr.io/sunggeunkim/regato-frontend`)
- Publishes **:80**, the only port the stack exposes.
- `depends_on: backend: condition: service_healthy`, so it only starts once the API answers.

Both services: `restart: unless-stopped`, `pull_policy: always`, image tag from `IMAGE_TAG` defaulting to `latest`.

## Day-2 operations

**Deploying** is automatic on push to master; see [cicd.md](cicd.md).

**Rolling back**:

```bash
ssh deploy@192.168.68.208
cd /opt/regato
IMAGE_TAG=sha-abc1234 docker compose -f docker-compose.prod.yml up -d
```

**The `IMAGE_TAG` trap.**
`.env` does not set `IMAGE_TAG`, so a bare `docker compose up` resolves `latest`, which may be newer than what is running.
When recreating a service by hand, always pass the running tag explicitly:
`IMAGE_TAG=<running-sha> docker compose -f docker-compose.prod.yml up -d --pull never <svc>`.

**Logs and shell**:

```bash
docker compose -f /opt/regato/docker-compose.prod.yml logs --tail=100 backend
docker exec -it regato-backend-1 /app/.venv/bin/python   # the venv python, not system python
```

**What survives what.**
A container restart loses nothing (state is in Postgres, Garage, and the two named volumes).
Destroying the volumes loses in-progress working files and the cached Whisper model (re-downloaded on next use); finished artifacts are all in the object store.
The database and object store are on TrueNAS and are not affected by anything done to this host.
On every backend start, jobs stuck in a live status are marked failed automatically, since a fresh process cannot have anything running; retry rescues them.

**Restart behavior.**
After a Proxmox host reboot, verify the GPU device nodes exist before blaming the app; the usual failure is `nvidia_uvm` not loaded on the host (see [gpu-transcription.md](gpu-transcription.md)).

## What this box trusts

- TrueNAS (192.168.68.205) for both Postgres and Garage; if TrueNAS is down, the app is down.
- The Proxmox host for the GPU device nodes.
- The Cloudflare connector in CT 210 for public reachability; the box itself has no public exposure and no TLS (see [networking.md](networking.md)).
- GHCR for images at deploy time only; a registry outage blocks deploys but not the running app.
