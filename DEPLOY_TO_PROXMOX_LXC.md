# Deploy regato to a Proxmox LXC via GitHub Actions

Stand up CI/CD that builds container images on push to `master`, ships them to
GHCR, and rolls out to a Proxmox LXC over Tailscale. The LXC sits behind the
existing Cloudflare Tunnel that already serves `regamoment.com`. Postgres and
Garage S3 already live on TrueNAS (`MIGRATE_DB_TO_TRUENAS.md`,
`MIGRATE_R2_TO_GARAGE.md`); this is the last piece — moving the app itself off
the dev box and onto Proxmox.

## Decisions baked in

- **Build off-box, deploy on-box.** GitHub Actions builds and pushes images to
  `ghcr.io/sunggeunkim/regato-{backend,frontend}`. The LXC only pulls — no
  build toolchain, no source code on the LXC.
- **Tailscale is for CI SSH only.** GHA joins the tailnet for the deploy job
  and SSHes to the LXC over its tailnet address. Public-internet traffic
  does **not** go through Tailscale — that's Cloudflare Tunnel's job.
  Tailscale here is just the deploy plumbing.
- **Public exposure via the existing Cloudflare Tunnel.** `regamoment.com`
  is already in Cloudflare DNS and already routed through a `cloudflared`
  running outside this LXC. The deploy adds one new ingress rule pointing
  the apex hostname at the new LXC. No proxy LXC. No router port-forward.
  No TLS to manage — Cloudflare terminates.
- **Single LXC, no proxy LXC.** Cloudflare Tunnel's ingress rules do
  hostname-based routing for free, so the original "shared proxy LXC"
  idea is unnecessary. When studyguide moves over, it gets its own LXC
  and one more ingress rule in the same tunnel.
- **Image tags:** every push to `master` produces `:sha-<short>` and updates
  `:latest`. Rollback = `IMAGE_TAG=sha-abc1234 docker compose -f
  docker-compose.prod.yml up -d` on the LXC.
- **Secrets stay on the LXC.** `/opt/regato/.env` is created once during
  setup and never touched by CI. The compose file references it via
  `env_file: ./.env`.

## Why this shape (vs. alternatives)

- **vs. self-hosted runner inside the LXC:** would skip the registry and the
  Tailscale step entirely, but means a long-lived GitHub-controlled process
  with shell access on the deploy box. Pull-based deploy via GHCR keeps the
  blast radius of a compromised CI to "can publish a bad image" rather than
  "owns the host."
- **vs. Tailscale Funnel for public exposure:** Cloudflare Tunnel already
  exists, uses the real domain, has no bandwidth cap, and keeps DNS in one
  place.
- **vs. dedicated proxy LXC running Caddy:** Cloudflare's ingress rules
  already do hostname routing per app. Per-app LXC + one ingress rule per
  app is strictly less infrastructure.
- **vs. native install (no Docker):** throws away the existing Dockerfiles
  and the reproducibility we get from images. Docker-in-LXC works fine on
  Proxmox with `nesting=1` and `keyctl=1`.
- **vs. Watchtower / GitOps polling:** polling adds latency and a moving
  part. Push-based SSH from CI is one fewer thing to monitor.

## One-time setup

### 1. Create the LXC on Proxmox

Privileged container so Docker-in-LXC behaves. On
`/etc/pve/lxc/<vmid>.conf`:

```
features: nesting=1,keyctl=1
unprivileged: 0
```

**Resources:** Debian 12, 4 vCPU / 8 GB RAM / **128 GB disk on
`data-lvm-thinpool`** (thin-provisioned — the 128 GB is a ceiling, not a
reservation).

> **Why 128 GB?** The pipeline writes source video, transcripts, scene
> thumbnails, and exports to `/app/data` (the `appdata` volume) and
> does **not** delete them after uploading to Garage. The volume grows
> unbounded. 128 GB on thin storage gives headroom; the Day-2 cleanup
> cron keeps actual usage in check.

> **Storage-driver sanity check.** After creating the LXC, run
> `docker info | grep "Storage Driver"` — it should say `overlay2`,
> not `vfs`. On `data-lvm-thinpool` (lvmthin → ext4) it picks
> `overlay2` automatically. (No ZFS on this host, so the classic
> `vfs` trap doesn't apply.)

### 2. Inside the LXC

```bash
# Docker
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker
docker info | grep "Storage Driver"   # must say overlay2

# Tailscale — hostname = "regato" (not "regato-lxc"; this is the SSH target)
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up --authkey=tskey-... --hostname=regato --ssh

# App directory
mkdir -p /opt/regato
cd /opt/regato

# Bootstrap .env (see "Environment file" section below for what to put in)
vim /opt/regato/.env

# Authenticate Docker to GHCR (one-time; needed for private images)
# Create a fine-grained GitHub PAT with "Packages: Read" scope, 1-year expiry.
# Record the expiry date in the box below.
echo "$GHCR_PAT" | docker login ghcr.io -u sunggeunkim --password-stdin

# Create a deploy user with a dedicated SSH key (don't reuse a personal key)
adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
mkdir -p /home/deploy/.ssh
vim /home/deploy/.ssh/authorized_keys   # paste the PUBLIC half of the CI SSH key
chmod 600 /home/deploy/.ssh/authorized_keys
chown -R deploy:deploy /home/deploy/.ssh
chown -R deploy:deploy /opt/regato

# Copy GHCR docker login creds to the deploy user so CI's `docker compose pull`
# (which runs as deploy over SSH) can authenticate
mkdir -p /home/deploy/.docker
cp /root/.docker/config.json /home/deploy/.docker/config.json
chown -R deploy:deploy /home/deploy/.docker
```

> **GHCR PAT expiry — fill in when created:**
>
> - PAT created: `____________________`
> - PAT expires: `____________________`
>
> When the rotation reminder fires, generate a new PAT (Packages: Read,
> 1-year expiry), re-run `docker login` on the LXC as both `root` and
> `deploy`, and update this box.

### 3. Environment file (`/opt/regato/.env`)

Start by copying the dev `.env`, then change:

| Variable | Prod value |
|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://...@192.168.68.205:5432/regato` (TrueNAS) |
| `S3_ENDPOINT_URL` | `http://192.168.68.205:30188` (Garage NodePort) |
| `STORAGE_BACKEND` | `s3` |
| `SESSION_SECRET_KEY` | reuse the dev value |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | same as dev (one OAuth client serves both) |
| `OPENAI_API_KEY` | same as dev (personal scale, no need to split billing) |
| `ADMIN_EMAIL` | `snugkim@gmail.com` |
| `FFMPEG_HWACCEL` | `none` (no GPU in the LXC; skip the NVENC probe) |
| `DATA_DIR` | leave unset — the Dockerfile sets `/app/data` |
| `HOST` / `PORT` | leave unset — the Dockerfile sets the right ones |

Do NOT commit this file.

### 4. GitHub repo secrets

Add these under **Settings → Secrets and variables → Actions**:

| Secret | Value |
|---|---|
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth client ID (scope: `auth_keys`, tag: `tag:ci`) |
| `TS_OAUTH_SECRET` | Tailscale OAuth client secret |
| `LXC_HOST` | Tailscale MagicDNS name of the LXC: `regato` |
| `LXC_USER` | `deploy` |
| `LXC_SSH_PRIVATE_KEY` | Private half of the deploy key (matches `authorized_keys` above) |

> **Tailscale ACL — leave alone.** A fresh tailnet is default-allow, which is
> what CI needs out of the box. Do not add a single restrictive ACL rule
> without also adding an `accept * → *` rule — any `acls:` block flips the
> tailnet to default-deny and would sever your other devices. No ACL changes
> are required for this deploy.

`GITHUB_TOKEN` is auto-injected; the `packages: write` permission in the
workflow lets it push to GHCR.

### 5. Cloudflare Tunnel ingress rules

The existing `cloudflared` already serves `regamoment.com` from the dev
box. The cutover plan adds a temporary `staging.regamoment.com` ingress
rule pointing at the new LXC for smoke-testing, then swaps the apex rule
over once verified.

If `cloudflared` runs from a `config.yml`:

```yaml
ingress:
  # Cutover-only: smoke-test the new LXC under HTTPS before swapping apex.
  - hostname: staging.regamoment.com
    service: http://<regato-lxc-LAN-IP>:80
  # Existing rule — still points at the dev box until we swap.
  - hostname: regamoment.com
    service: http://<dev-box>:80
  - service: http_status:404
```

If the tunnel is managed through the Cloudflare Zero Trust dashboard,
add `staging.regamoment.com` as a new public hostname on the existing
tunnel.

Create the DNS record:

```
cloudflared tunnel route dns <tunnel-name> staging.regamoment.com
```

### 6. Google OAuth

Already configured. `https://regamoment.com` and
`https://regamoment.com/api/auth/callback` were registered on the OAuth
client when the dev box served the domain. No change needed.

### 7. First deploy

Trigger manually first so you can watch it:

```
gh workflow run "Build and deploy"
gh run watch
```

Or push a no-op commit to `master`. The job builds both images, pushes to
GHCR, scps `docker-compose.prod.yml` to `/opt/regato/`, runs `docker compose
pull && up -d`, and curls `/api/health` until it answers.

### 8. Cutover

1. Hit `https://staging.regamoment.com` and verify end-to-end: login,
   transcript runs, export finishes, files land in Garage.
2. Edit the Cloudflare Tunnel config: change the `regamoment.com`
   ingress rule's `service:` to point at the new LXC.
3. Drop the `staging.regamoment.com` rule (and its DNS record) once
   the apex is live on the new LXC.
4. On the dev box: `docker compose down` to stop the old stack so it
   isn't competing for the shared TrueNAS Postgres / Garage state.

## Day-2 operations

**Rollback to a previous image:**

```bash
ssh deploy@regato
cd /opt/regato
IMAGE_TAG=sha-abc1234 docker compose -f docker-compose.prod.yml up -d
```

(Substitute the SHA you want from `git log` or the GHA run history.)

**Manual deploy (no CI):**

```bash
ssh deploy@regato
cd /opt/regato
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d --remove-orphans
```

**Tail logs:**

```bash
docker compose -f /opt/regato/docker-compose.prod.yml logs -f --tail=200
```

**Schema migrations:** `main.py` runs `ALTER TABLE ... ADD COLUMN IF NOT
EXISTS` on startup against the TrueNAS Postgres — no separate migration step
in CI.

**`appdata` volume cleanup.** The pipeline never deletes local files
after uploading to Garage, so `/var/lib/docker/volumes/regato_appdata/_data/`
grows unbounded. Add a cron on the LXC:

```cron
# /etc/cron.d/regato-cleanup
0 3 * * * root find /var/lib/docker/volumes/regato_appdata/_data/jobs    -type f -mtime +14 -delete
0 3 * * * root find /var/lib/docker/volumes/regato_appdata/_data/uploads -type f -mtime +14 -delete
```

(Adjust the retention window if you want longer local caching.)

**GHCR PAT rotation.** The fine-grained PAT used for `docker login
ghcr.io` expires after 1 year. When the scheduled reminder fires:

1. Generate a new fine-grained PAT (Packages: Read, 1-year expiry).
2. `ssh deploy@regato`
3. `echo "$NEW_PAT" | docker login ghcr.io -u sunggeunkim --password-stdin`
4. Repeat as `root` (or `sudo -i`) so root's `~/.docker/config.json` is
   also refreshed.
5. Update the recorded expiry date in section 2 of this doc.

## Future improvements (out of scope for this work)

- **studyguide LXC** with the same shape: its own LXC, its own pipeline,
  one more ingress rule on the same Cloudflare Tunnel
  (`studyguide.com` → `http://studyguide-lxc:80`). No proxy LXC needed
  long-term.
- **Local-file cleanup in the pipeline itself.** Today every job's
  intermediate files persist on the LXC forever (Garage holds the
  canonical copies). A `try/finally` cleanup at the end of
  `run_pipeline` would let us drop the cron and shrink the rootfs.
  Real pipeline change with its own testing surface — punt until the
  cron stops feeling sufficient.
