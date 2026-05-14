---
name: regato-proxmox-host-claude-runs-in-w11-vm
description: "Claude Code typically runs in WSL on the w11 Windows VM (VMID 223) on the Proxmox host \"ai\" — operations that stop/reboot 223 will sever the Claude session."
metadata: 
  node_type: memory
  type: project
  originSessionId: a951566f-98d9-4cb6-b4e4-8fb771330fc4
---

The user's Proxmox host is named `ai` (192.168.68.x LAN). On it run several
VMs/LXCs; one of them is **w11 (VMID 223)**, a Windows 11 VM. Claude Code
typically runs inside **WSL on w11**, so the Claude session is hosted on the
VM it might otherwise suggest reconfiguring.

**Why this matters:** any operation that requires stopping w11 (e.g.,
removing the GPU passthrough from w11 so the host can claim it for LXC
use), or rebooting the Proxmox host, will sever the Claude session
mid-task.

**How to apply:**
- Before recommending `qm shutdown 223`, `qm stop 223`, host reboots,
  or anything that detaches resources w11 currently depends on, flag
  the connectivity impact and propose a continuation path: either
  (a) execute the disruptive step from a different shell (laptop SSH
  directly to `root@ai`), or (b) defer the disruptive work to a new
  session run from somewhere other than w11.
- The GPU passthrough work specifically (move RTX 3080 Ti from w11 to
  Proxmox host → LXCs) requires w11 shutdown + Proxmox host reboot, so
  it cannot be driven from a Claude session running inside w11.
- For deployment work that doesn't touch w11 itself, this isn't a
  problem — only the GPU/passthrough/host-reboot operations are
  affected.

Related: [[truenas_infra]] (TrueNAS at 192.168.68.205 hosts shared
Postgres + Garage).
