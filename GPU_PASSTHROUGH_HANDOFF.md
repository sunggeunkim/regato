# GPU Passthrough Handoff — resume here after w11 reboot

This file captures mid-flight session state so a new Claude Code session
(or you alone) can pick up after w11 reboots.

## What we're doing

Moving the RTX 3080 Ti **off** w11 (VMID 223, currently has PCIe
passthrough) and **onto the Proxmox host directly**, so that LXCs
(regato now, studyguide later) can share the GPU via device passthrough.
This requires shutting down w11 — which kills the Claude session that
drafted this plan, since it runs in WSL on w11.

## State as of this snapshot

- **PR #8** (`deploy-to-lxc` branch) is open: deploy workflow,
  `docker-compose.prod.yml`, `DEPLOY_TO_PROXMOX_LXC.md`. **Don't merge
  it yet.**
- **master** is at `f3625bf` (PR #7 Garage migration squash-merged).
- **LXC 225 does NOT exist yet.** Creation deferred until after GPU is
  reclaimed, so we can add device passthrough to its config before
  first start.
- **w11 has the GPU** via `hostpci0: 0000:01:00,pcie=1,x-vga=1` in
  `/etc/pve/qemu-server/223.conf`. `vfio-pci` driver currently bound.
- **Blacklists in play:** `/etc/modprobe.d/blacklist.conf` and
  `/etc/modprobe.d/pve-blacklist.conf` both contain `blacklist nvidia`
  — must be removed before installing the NVIDIA driver.
- **Stale config:** `/etc/modprobe.d/vfio.conf` has IDs for a GTX
  1050 Ti (`10de:1c82,10de:0fb9`) that's not in the system anymore.
  Safe to delete.

## Decisions baked into PR #8 (don't re-litigate)

- Single regato LXC (no proxy LXC). CT ID 225, Debian 12, **privileged**,
  4 vCPU / 8 GB / 128 GB rootfs on `data-lvm-thinpool`, features
  `nesting=1` (keyctl only applies to unprivileged containers and is
  greyed out in the UI for privileged — skip it), hostname `regato`,
  static IP on 192.168.68.x.
- Public exposure via the **existing Cloudflare Tunnel** → apex
  `regamoment.com`. Cutover via temporary `staging.regamoment.com`.
- Tailscale: CI SSH only. Skip ACL changes.
- GHCR private images; fine-grained PAT, 1-year expiry.
- `appdata` accumulation accepted; cleanup cron in Day-2 runbook.
- `whisper_cache` volume added so Whisper model survives container recreate.

## NEW decision (executing now, NOT in PR #8 yet)

- Share RTX 3080 Ti across LXCs via device passthrough (`lxc.mount.entry`
  lines on `/dev/nvidia*`). 12 GB VRAM shared pool. No PCIe passthrough,
  no exclusive ownership.
- App flips to `FFMPEG_HWACCEL=cuda`, `WHISPER_DEVICE=cuda`,
  `WHISPER_COMPUTE_TYPE=float16` in `/opt/regato/.env`.
- `docker-compose.prod.yml` gets `deploy.resources.reservations.devices`
  for `nvidia` on the backend service. **This change is not yet on
  the branch.**

---

## Step 1 — before shutting w11 down (do this NOW)

From the Proxmox host shell (`root@ai`):

```bash
# 1a. Detach GPU from w11's config
sed -i '/^hostpci0:/d' /etc/pve/qemu-server/223.conf
grep hostpci /etc/pve/qemu-server/223.conf      # should print nothing

# 1b. (Optional) Give w11 a virtual VGA so it can boot without the GPU.
#     If you skip this, w11 boots blind after the GPU is gone.
sed -i 's/^vga: none$/vga: std/' /etc/pve/qemu-server/223.conf

# 1c. Shut Windows down
qm shutdown 223
qm status 223                                    # → status: stopped
```

## Step 2 — undo the NVIDIA blacklists (from a shell NOT inside w11)

After step 1, w11 is down and the Claude session is gone. Continue
from the Proxmox web UI's built-in **Shell** button on the `ai` node,
or SSH from your laptop directly to `root@ai`.

```bash
sed -i '/^blacklist nvidia$/d' /etc/modprobe.d/blacklist.conf
sed -i '/^blacklist nvidia$/d' /etc/modprobe.d/pve-blacklist.conf

# Verify — should NOT show "blacklist nvidia".
# "blacklist nvidiafb" and "blacklist nouveau" are fine to keep.
grep -r nvidia /etc/modprobe.d/

# Optional cleanup of stale vfio.conf (its IDs are for a GTX 1050 Ti
# that's no longer in the system)
rm /etc/modprobe.d/vfio.conf

# Rebuild initramfs
update-initramfs -u -k all

# REBOOT NOW. The currently-running kernel still has the old blacklist in
# effect and vfio-pci is still bound to the GPU from before w11 shutdown.
# Without this reboot, the next step's driver install will fail with
# "GPU 0000:01:00.0 is already bound to vfio-pci."
reboot
```

After this reboot, verify the GPU is free before installing the driver:

```bash
lspci -k -s 01:00.0
# "Kernel driver in use:" should be empty/absent — no driver yet,
# which is correct. Should NOT say vfio-pci.

lsmod | grep -E 'nouveau|nvidia'
# Neither should be loaded.
```

If `lspci` still shows `vfio-pci`, check `/proc/cmdline` for a
`vfio-pci.ids=10de:2208` GRUB token; if present, edit
`/etc/default/grub` to remove it, `update-grub`, reboot again.

## Step 3 — install NVIDIA driver on the Proxmox host

```bash
# Enable contrib + non-free repos
sed -i 's/^deb \(http[^ ]*\) bookworm main$/deb \1 bookworm main contrib non-free non-free-firmware/' /etc/apt/sources.list
apt update

# Kernel headers for running Proxmox kernel + build tools
apt install -y pve-headers-$(uname -r) build-essential gcc make pkg-config libglvnd-dev

# Download the latest "Production Branch" driver from
# https://www.nvidia.com/Download/index.aspx (Linux 64-bit).
# Example below uses 550.144.03 — substitute current version.
cd /root
wget https://us.download.nvidia.com/XFree86/Linux-x86_64/550.144.03/NVIDIA-Linux-x86_64-550.144.03.run
chmod +x NVIDIA-Linux-x86_64-550.144.03.run

# Install with DKMS so kernel updates rebuild the module automatically.
# Idempotent — safe to re-run if a prior attempt failed.
./NVIDIA-Linux-x86_64-550.144.03.run --dkms

# IMPORTANT: keep this .run file. You'll re-use the same file inside
# the LXC with different flags (--no-kernel-module).

# Reboot once more so module loading settles cleanly.
reboot
```

## Step 4 — after second host reboot, verify

```bash
lspci -k -s 01:00.0
# Expect "Kernel driver in use: nvidia"  (NOT vfio-pci)

nvidia-smi
# Expect the RTX 3080 Ti table, no processes.

# Bring w11 back up if you want it (will run without GPU now)
qm start 223
```

## Step 5 — resume work from a new Claude Code session inside w11

Once w11 is back, open a new Claude Code session. Tell it:

> "Resuming the regato deploy work. Read
> `/home/sukim/regato/GPU_PASSTHROUGH_HANDOFF.md` for context. The
> Proxmox host now has the NVIDIA driver installed. Walk me through
> the remaining work: creating LXC 225, adding GPU passthrough,
> installing matching NVIDIA userland inside the LXC, installing
> nvidia-container-toolkit, smoke-testing GPU-in-Docker, and amending
> PR #8 to ship GPU-enabled."

The session will have access to the project memories
(`proxmox_host_topology.md`, `truenas_infra.md`) and can read this
file plus `DEPLOY_TO_PROXMOX_LXC.md` for the rest of the context.

---

## Reference — what the new session will need to do

Sketch only; the new session will detail each.

### A. Create LXC 225 via Proxmox UI

- Debian 12, privileged (unchecked "Unprivileged"), CT ID 225
- Hostname: `regato`
- 4 vCPU / 8192 MiB RAM / 0 swap
- Rootfs: `data-lvm-thinpool`, 128 GB
- Net: static IP on 192.168.68.x, vmbr0 bridge
- After create: Options → Features → check Nesting (keyctl is greyed
  out for privileged containers — skip it)
- **Don't start yet.**

### B. Add GPU passthrough + Docker-friendliness to `/etc/pve/lxc/225.conf`

Majors on this host (RTX 3080 Ti, driver 550.x), verified via
`ls -la /dev/nvidia* /dev/nvidia-caps/`:

- **195** → `nvidia0`, `nvidiactl`
- **505** → `nvidia-uvm`, `nvidia-uvm-tools` (dynamically assigned;
  re-check after kernel/driver upgrades)
- **234** → `nvidia-caps/nvidia-cap1`, `nvidia-cap2`
- No `/dev/nvidia-modeset` — modeset module not loaded; safe to omit.

Append to `/etc/pve/lxc/225.conf`:

```
lxc.cgroup2.devices.allow: c 195:* rwm
lxc.cgroup2.devices.allow: c 505:* rwm
lxc.cgroup2.devices.allow: c 234:* rwm
lxc.mount.entry: /dev/nvidia0 dev/nvidia0 none bind,optional,create=file
lxc.mount.entry: /dev/nvidiactl dev/nvidiactl none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-uvm dev/nvidia-uvm none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-uvm-tools dev/nvidia-uvm-tools none bind,optional,create=file
lxc.mount.entry: /dev/nvidia-caps dev/nvidia-caps none bind,optional,create=dir
lxc.apparmor.profile: unconfined
```

Notes:
- `create=dir` on the caps line — `nvidia-caps` is a directory, not a
  char device file.
- The cgroup `devices.allow` lines are belt-and-suspenders for a
  privileged container (privileged CTs default to allowing all
  devices) but harmless to keep.
- `lxc.apparmor.profile: unconfined` is **required for Docker**.
  Without it, runc fails on container start with
  `open sysctl net.ipv4.ip_unprivileged_port_start file: reopen fd 8:
  permission denied` — Proxmox's default AppArmor profile blocks the
  sysctl write that newer runc does during init. Marginal security
  cost in a solo home-lab CT.

### C. Start LXC, install matching NVIDIA userland (no kernel module)

Inside LXC 225, install build prereqs and re-download the same `.run`
that was used on the host (version must match exactly):

```bash
apt update
apt install -y wget gnupg pkg-config libglvnd-dev gcc make

cd /root
wget https://us.download.nvidia.com/XFree86/Linux-x86_64/550.144.03/NVIDIA-Linux-x86_64-550.144.03.run
chmod +x NVIDIA-Linux-x86_64-550.144.03.run

# Use plural --no-kernel-modules + extra flags to skip the
# kernel-source probe (singular --no-kernel-module still probes for
# sources and fails with "Unable to find the kernel source tree").
./NVIDIA-Linux-x86_64-550.144.03.run \
    --no-kernel-modules \
    --no-drm \
    --no-nouveau-check \
    --no-check-for-alternate-installs

nvidia-smi   # should print the same GPU table as the host
```

Ignorable installer prompts: X library paths, 32-bit compat, Vulkan
ICD loader, "nvidia-uvm already loaded". Say **No** to nvidia-xconfig.

### D. Docker + nvidia-container-toolkit

```bash
# gnupg already installed in step C; install docker
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker

# Sanity check docker itself
docker run --rm hello-world

# NVIDIA container toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  > /etc/apt/sources.list.d/nvidia-container-toolkit.list

apt update
apt install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker

# Full-chain smoke test
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

### E. Continue with the rest of DEPLOY_TO_PROXMOX_LXC.md

Tailscale, deploy user, GHCR login, `.env` (with `FFMPEG_HWACCEL=cuda`,
`WHISPER_DEVICE=cuda`, `WHISPER_COMPUTE_TYPE=float16`), GitHub secrets,
Cloudflare Tunnel staging ingress rule.

### F. Amend PR #8

Add to `docker-compose.prod.yml` backend service:

```yaml
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
```

Update `DEPLOY_TO_PROXMOX_LXC.md` with the GPU passthrough steps
(host driver install, LXC config block, in-LXC userland install,
nvidia-container-toolkit). Force-push to `deploy-to-lxc`.

---

## Troubleshooting if anything goes wrong before resuming

- **`nvidia-smi` on host fails after step 4:** check
  `/etc/modprobe.d/*.conf` for lingering `blacklist nvidia`; check
  `dmesg | grep -i nvidia` for module-load errors; verify
  `cat /proc/cmdline` doesn't contain `vfio-pci.ids=10de:2208` or
  similar (if it does, edit `/etc/default/grub`, run `update-grub`,
  reboot).
- **`lspci -k -s 01:00.0` still says `vfio-pci`:** `grep -r vfio /etc/`
  for stragglers. The vfio kernel modules can stay loaded harmlessly;
  what matters is no config telling them to claim `10de:2208`.
- **w11 won't boot:** you forgot step 1b. Set `vga: std` in
  `/etc/pve/qemu-server/223.conf`.

## Delete this file when done

This is session handoff state, not project documentation. Once the
deploy is GPU-enabled and stable, `rm GPU_PASSTHROUGH_HANDOFF.md`.
