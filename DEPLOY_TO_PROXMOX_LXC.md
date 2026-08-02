# Deploy regato to a Proxmox LXC via GitHub Actions

Stand up CI/CD that, on push to `master`, runs the test suite, builds container
images, ships them to GHCR, and rolls out to a Proxmox LXC over Tailscale. The
build job waits on the suite (`.github/workflows/tests.yml`, called from
`deploy.yml`), so a red run never reaches the host. The LXC sits behind the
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

> **Shortcut for additional GPU LXCs.** A baseline template
> (`gpu-docker-template`, CT 999) already exists with Debian 12 +
> NVIDIA userland + Docker + nvidia-container-toolkit pre-installed.
> Clone from it (`pct clone 999 <newid> --hostname <name>`) and skip
> straight to step 2's Tailscale block — the GPU bits are already
> baked in. The instructions below are for a from-scratch build, kept
> as the authoritative recipe and for the case where the template is
> out of date relative to the host driver.

Privileged container so Docker-in-LXC behaves. In the Proxmox UI:
Debian 12, **unprivileged unchecked**, Features → check **Nesting**
(keyctl is greyed out for privileged CTs — skip it). Result in
`/etc/pve/lxc/<vmid>.conf`:

```
features: nesting=1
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

**Don't start the CT yet** — append the GPU passthrough + AppArmor
block first, since some of these can only be added while the CT is
stopped.

GPU device majors on the host (RTX 3080 Ti, driver 550.x). Verify with
`ls -la /dev/nvidia* /dev/nvidia-caps/` on the Proxmox host before
adding the block; the **195** major is stable but **505** (UVM) and
**234** (caps) are dynamically assigned and can change after a driver
upgrade:

| Major | Devices                                              |
|-------|------------------------------------------------------|
| 195   | `nvidia0`, `nvidiactl`                               |
| 505   | `nvidia-uvm`, `nvidia-uvm-tools`                     |
| 234   | `nvidia-caps/nvidia-cap1`, `nvidia-cap2`             |

First, ensure the host has the **TUN** module loaded and persisted —
needed by Tailscale (and any other userspace-tunnel tool) inside the
LXC:

```bash
# On the Proxmox host
modprobe tun
echo tun > /etc/modules-load.d/tun.conf
ls -la /dev/net/tun     # expect: crw-rw-rw- 1 root root 10, 200 ...
```

Then append to `/etc/pve/lxc/<vmid>.conf`:

```
lxc.cgroup2.devices.allow: c 195:* rwm
lxc.cgroup2.devices.allow: c 505:* rwm
lxc.cgroup2.devices.allow: c 234:* rwm
lxc.cgroup2.devices.allow: c 10:200 rwm
lxc.mount.entry: /dev/nvidia0 dev/nvidia0 none bind,optional,create=file
lxc.mount.entry: /dev/nvidiactl dev/nvidiactl none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-uvm dev/nvidia-uvm none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-uvm-tools dev/nvidia-uvm-tools none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-caps dev/nvidia-caps none bind,optional,create=dir
lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
lxc.apparmor.profile: unconfined
```

Notes:
- `create=dir` on the caps line — `nvidia-caps` is a directory, not
  a char device file. There is no `/dev/nvidia-modeset` on this host
  (modeset module isn't loaded); safe to omit.
- `c 10:200` + `/dev/net/tun` is the **TUN** passthrough — without
  it `tailscaled` inside the CT fails with `is CONFIG_TUN enabled in
  your kernel? modprobe tun failed`. TUN passthrough only works if
  the host has loaded the module (step above).
- The cgroup `devices.allow` lines are belt-and-suspenders on a
  privileged CT (privileged CTs default to allowing all devices) but
  harmless to keep.
- `lxc.apparmor.profile: unconfined` is **required for Docker** —
  without it, runc fails on container start with
  `open sysctl net.ipv4.ip_unprivileged_port_start file: reopen fd 8:
  permission denied` (Proxmox's default AppArmor profile blocks the
  sysctl write that newer runc does during init). Marginal security
  cost in a solo home-lab CT; the CT still has cgroups, namespaces,
  and capability bounds.

Then `pct start <vmid>` and verify `ls -la /dev/nvidia* /dev/net/tun`
inside the CT shows the same majors as the host.

### 2. Inside the LXC

> **Skip this entire section if cloning from CT 999** — Docker, the
> NVIDIA userland, and nvidia-container-toolkit are already installed.
> Jump to the Tailscale block.

```bash
# Apt prereqs (Debian 12 minimal template lacks gnupg, wget, etc.)
apt update
apt install -y wget gnupg pkg-config libglvnd-dev gcc make

# --- NVIDIA userland (must match the host driver version exactly) ---
# Check host version first: `nvidia-smi | head -3` on the Proxmox host.
# Replace 550.144.03 below with whatever the host has.
cd /root
wget https://us.download.nvidia.com/XFree86/Linux-x86_64/550.144.03/NVIDIA-Linux-x86_64-550.144.03.run
chmod +x NVIDIA-Linux-x86_64-550.144.03.run

# --no-kernel-modules (plural) skips the kernel-source probe; the host
# already owns the kernel module. The singular --no-kernel-module still
# probes for sources and fails with "Unable to find the kernel source
# tree." Other flags suppress irrelevant checks for a headless CT.
./NVIDIA-Linux-x86_64-550.144.03.run \
    --no-kernel-modules \
    --no-drm \
    --no-nouveau-check \
    --no-check-for-alternate-installs

# Ignorable installer prompts: X library paths, 32-bit compat, Vulkan
# ICD loader, "nvidia-uvm already loaded". Say No to nvidia-xconfig.

nvidia-smi    # must print the same GPU table as the host

# --- Docker ---
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker
docker info | grep "Storage Driver"   # must say overlay2

# --- nvidia-container-toolkit (exposes the GPU to Docker containers) ---
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt update
apt install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker

# Full-chain smoke test — host kernel module → LXC userland → Docker
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi

# Tailscale — hostname = "regato" (not "regato-lxc"; this is the SSH target).
# Do NOT pass --ssh. Tailscale SSH would bind port 22 to tailscaled and
# require a tailnet `ssh:` ACL rule (we don't have one — fresh tailnet is
# default-allow at the network layer but Tailscale SSH is a separate
# permission system that defaults to deny). The deploy job authenticates
# with the deploy user's SSH key via OpenSSH instead. Adding --ssh here
# makes the deploy job fail with
# "tailscale: tailnet policy does not permit you to SSH to this node".
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up --authkey=tskey-... --hostname=regato

# App directory
mkdir -p /opt/regato
cd /opt/regato

# Bootstrap .env (see "Environment file" section below for what to put in)
vim /opt/regato/.env

# Authenticate Docker to GHCR (one-time; needed for private images).
#
# Use a CLASSIC PAT, not fine-grained. Fine-grained PATs don't have a
# Packages permission for personal-namespace (`ghcr.io/sunggeunkim/...`)
# packages — only for org-owned packages. This is a long-standing GitHub
# limitation, not a UI quirk.
#
#   https://github.com/settings/tokens/new
#   Scope:       read:packages   (the only scope needed)
#   Expiration:  Custom → 1 year
#   Note:        regato-lxc-ghcr-pull
#
# Token looks like `ghp_...` (classic), not `github_pat_...` (fine-grained).
# Record the expiry date in the box below.
#
# `read -rs` reads the token without echoing or saving it to bash history.
read -rs GHCR_PAT      # paste the ghp_... token, press Enter
echo "$GHCR_PAT" | docker login ghcr.io -u sunggeunkim --password-stdin
unset GHCR_PAT

# Create a deploy user with a dedicated SSH key (don't reuse a personal key).
#
# Generate the keypair on your DEV BOX (not the LXC) first. ssh-keygen
# produces two related files: the PRIVATE KEY (the secret) and the
# PUBLIC KEY (safe to share). Servers that should accept the login
# store the public key; the client that does the logging-in keeps the
# private key.
#
#     ssh-keygen -t ed25519 -f ~/.ssh/regato_deploy_ci -N "" -C "regato-ci-deploy"
#
# That writes two files:
#     ~/.ssh/regato_deploy_ci       PRIVATE KEY — paste into the GitHub
#                                   Actions secret LXC_SSH_PRIVATE_KEY
#                                   later. Never share or commit.
#     ~/.ssh/regato_deploy_ci.pub   PUBLIC KEY — `cat` it, copy the
#                                   single `ssh-ed25519 AAAA... regato-
#                                   ci-deploy` line, paste it into the
#                                   authorized_keys file below.

adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
mkdir -p /home/deploy/.ssh
vim /home/deploy/.ssh/authorized_keys   # paste the PUBLIC half (the .pub contents)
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
| `FFMPEG_HWACCEL` | `cuda` (the LXC has the RTX 3080 Ti via device passthrough; use NVENC) |
| `WHISPER_DEVICE` | `cuda` |
| `WHISPER_COMPUTE_TYPE` | `float16` |
| `DATA_DIR` | leave unset — the Dockerfile sets `/app/data` |
| `HOST` / `PORT` | leave unset — the Dockerfile sets the right ones |

Do NOT commit this file.

### 4. GitHub repo secrets

Add these under **Settings → Secrets and variables → Actions** on the
[`regato`](https://github.com/sunggeunkim/regato) repo. Note this is
the repo's Settings tab at the top, not the user/account Settings:

| Secret | Value |
|---|---|
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth client ID (scope: `auth_keys`, tag: `tag:ci`) |
| `TS_OAUTH_SECRET` | Tailscale OAuth client secret |
| `LXC_HOST` | Tailscale MagicDNS name of the LXC: `regato` |
| `LXC_USER` | `deploy` |
| `LXC_SSH_PRIVATE_KEY` | Contents of `~/.ssh/regato_deploy_ci` (the private key file from step 2) |

**How to add a secret** — two options:

- **Web UI**: `Settings → Secrets and variables → Actions → New
  repository secret`. Name and value, click *Add secret*. GitHub never
  shows the value back; you can only update or delete after.
- **`gh` CLI** (avoids clipboard-mangling of multi-line values like
  the SSH private key):
  ```bash
  gh secret set LXC_SSH_PRIVATE_KEY --repo sunggeunkim/regato \
      < ~/.ssh/regato_deploy_ci
  gh secret set LXC_HOST --repo sunggeunkim/regato --body "regato"
  gh secret set LXC_USER --repo sunggeunkim/regato --body "deploy"
  # Repeat with --body "..." for the Tailscale ones.
  ```

For `LXC_SSH_PRIVATE_KEY` specifically — paste the **entire** file
contents including the `-----BEGIN OPENSSH PRIVATE KEY-----` and
`-----END OPENSSH PRIVATE KEY-----` lines and the trailing newline.
The `gh secret set ... < file` form handles this correctly; the web
paste can mangle line endings on Windows clipboards.

> **Tailscale ACL — leave alone.** A fresh tailnet is default-allow, which is
> what CI needs out of the box. Do not add a single restrictive ACL rule
> without also adding an `accept * → *` rule — any `acls:` block flips the
> tailnet to default-deny and would sever your other devices. No ACL changes
> are required for this deploy.

`GITHUB_TOKEN` is auto-injected; the `packages: write` permission in the
workflow lets it push to GHCR.

### 5. Cloudflare Tunnel ingress rules

Two paths depending on whether there's a live prod to keep running
during cutover:

**(a) Cold cutover — nothing currently serves the apex.** Just point
`regamoment.com` at the new LXC directly. No staging subdomain, no
two-step. Edit the existing tunnel's ingress rule (or add a new public
hostname in the Zero Trust dashboard) to:

```yaml
ingress:
  - hostname: regamoment.com
    service: http://<regato-lxc-LAN-IP>:80
  - service: http_status:404
```

Done. Skip Step 8 (Cutover) entirely.

**(b) Hot cutover — dev box is currently serving prod traffic.** Run
the new LXC under a temporary `staging.regamoment.com` subdomain
first, smoke-test end-to-end, then swap the apex over. Requires also
adding `https://staging.regamoment.com/api/auth/callback` as an
authorized redirect URI in the Google OAuth client (delete it after
cutover).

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
tunnel instead. Create the DNS record:

```
cloudflared tunnel route dns <tunnel-name> staging.regamoment.com
```

Then proceed to Step 8 once smoke-tested.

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

Or push a no-op commit to `master`. The run first executes the backend and
frontend test jobs; only if they pass does the build job start. It builds both
images, pushes to GHCR, scps `docker-compose.prod.yml` to `/opt/regato/`, runs
`docker compose pull && up -d`, and curls `/api/health` until it answers.

### 8. Cutover

> **Skip this step if you took path (a) in Step 5** — the apex
> already points at the new LXC, there's nothing to cut over from.

1. Hit `https://staging.regamoment.com` and verify end-to-end: login,
   transcript runs, export finishes, files land in Garage.
2. Edit the Cloudflare Tunnel config: change the `regamoment.com`
   ingress rule's `service:` to point at the new LXC.
3. Drop the `staging.regamoment.com` rule (and its DNS record) once
   the apex is live on the new LXC.
4. Remove `https://staging.regamoment.com/api/auth/callback` from the
   Google OAuth client's authorized redirect URIs.
5. On the dev box: `docker compose down` to stop the old stack so it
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
  long-term. Clone from the baseline GPU template (CT 999,
  `gpu-docker-template`) to skip the Docker + NVIDIA userland +
  nvidia-container-toolkit reinstall — but the per-CT GPU passthrough
  block and `lxc.apparmor.profile: unconfined` still need to be added
  to the new CT's `.conf` (clone copies them by default; verify with
  `cat /etc/pve/lxc/<newid>.conf` after cloning, re-add if missing).
- **Local-file cleanup in the pipeline itself.** Today every job's
  intermediate files persist on the LXC forever (Garage holds the
  canonical copies). A `try/finally` cleanup at the end of
  `run_pipeline` would let us drop the cron and shrink the rootfs.
  Real pipeline change with its own testing surface — punt until the
  cron stops feeling sufficient.
