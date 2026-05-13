# Migrate regato Object Store: Cloudflare R2 → Garage on TrueNAS SCALE

Move regato's object storage off Cloudflare R2 and onto the
[Garage](https://garagehq.deuxfleurs.fr/) instance already running on TrueNAS
(installed for `studyguide`). Postgres already lives on TrueNAS
(`MIGRATE_DB_TO_TRUENAS.md`); this removes the last off-host dependency for
media files.

## Decisions baked in

- **Reuse the existing Garage app** on TrueNAS — same model as Postgres
  (one shared instance, one bucket per project). No new app install.
- TrueNAS host: `<truenas-host>`. Garage S3 API exposed on NodePort
  `<garage-nodeport>` (TrueNAS k8s NodePort range, not Garage's default `:3900`).
  Verified reachable: `nc -zv <truenas-host> <garage-nodeport>` → succeeded.
- Bucket: `regamoment` (mirrors current R2 bucket name so the keys we've
  already written stay valid — no DB rewrites needed).
- New per-app access key (`regato-app`) scoped to the `regamoment` bucket
  only. Don't reuse studyguide's key.
- Credentials kept in `/home/sukim/regato/garage_keys.txt` (do not commit).

## Why Garage (vs MinIO, SeaweedFS, R2 forever)

- Already running on TrueNAS for studyguide — no new infra to learn.
- S3-compatible with `boto3`; only the endpoint, keys, and addressing style
  change. Code change required: forcing path-style addressing (already done
  in `services/storage.py`). Virtual-hosted style would need DNS for
  `<bucket>.<truenas-ip>` which doesn't resolve on LAN.
- No egress fees for LAN-local media access during dev.

R2 stays a viable fallback — the storage code is endpoint-agnostic.

## Code changes (already landed)

Two changes shipped together as part of this migration:

1. **Path-style addressing.** `backend/app/services/storage.py` now constructs
   the boto3 client with `Config(s3={"addressing_style": "path"})`. No-op for
   R2 and AWS S3 (both accept path-style) but **required** for Garage at a
   raw IP endpoint, since virtual-hosted style needs DNS for
   `<bucket>.<truenas-ip>` which doesn't resolve on LAN.

2. **Backend proxies media bytes; no more presigned URLs.** Previously the
   `/api/clips/...`, `/api/audio/...`, `/api/watermarks/...`, `/api/overlays/...`
   handlers redirected the browser to an R2 presigned URL. With Garage on a
   private LAN IP that doesn't work for remote users (`https://regatomoment.com`
   page can't load `http://<truenas-host>:<garage-nodeport>/...` resources — mixed content,
   and the LAN IP isn't routable from the internet anyway). The new
   `r2_stream(key, range_header)` helper in `services/storage.py` reads from
   Garage and streams bytes back through the backend, forwarding HTTP `Range`
   headers so HTML5 video seeking still works (returns 206 with
   `Content-Range`). Same pattern studyguide uses for `stugen.net`.

Verify both before starting the rest of the migration:

```bash
grep -n "addressing_style" backend/app/services/storage.py
grep -n "def r2_stream" backend/app/services/storage.py
```

`backend/.env.example` documents the Garage endpoint shape alongside the R2
shape.

## Phase 1 — Garage setup (you do this over SSH to TrueNAS)

The Garage app is already installed and serving studyguide. We only need to
add a bucket + key for regato.

### 1.1 SSH into TrueNAS and reach the Garage CLI

The `garage` binary lives inside the app's Docker container, not on the host
PATH — and the image is `FROM scratch` so the binary is at `/garage` (root),
not on the container's PATH either. From a TrueNAS SSH session:

```bash
ssh <truenas-user>@<truenas-host>

# Confirm the container is running
sudo docker ps --format '{{.Names}}' | grep -i garage
# → should print: ix-garage-garage-1  (and possibly ix-garage-web-1)

# Sanity check — note the absolute path /garage
sudo docker exec ix-garage-garage-1 /garage status
# → should print "HEALTHY NODES" with one row
```

For convenience over the rest of Phase 1, add a shell alias on the TrueNAS
host (in `~/.zshrc`) so the commands below can be typed verbatim:

```bash
alias garage='sudo docker exec -i ix-garage-garage-1 /garage'
```

`source ~/.zshrc` (or open a new SSH session) to pick it up. The Phase 1.2
and 1.3 commands below are written with the explicit `sudo docker exec` form
for copy-pasteability without the alias.

### 1.2 Create the bucket

```bash
sudo docker exec ix-garage-garage-1 /garage bucket create regamoment
sudo docker exec ix-garage-garage-1 /garage bucket list
# → should now show "regamoment" alongside "studyguide-sources"
```

### 1.3 Create a regato-scoped access key

```bash
sudo docker exec ix-garage-garage-1 /garage key create regato-app
# → prints Key ID + Secret access key. The SECRET IS SHOWN ONLY ONCE.
#   Copy both into /home/sukim/regato/garage_keys.txt on the dev box
#   immediately.

sudo docker exec ix-garage-garage-1 /garage bucket allow \
  --read --write --owner regamoment --key regato-app
```

`--owner` lets the key see bucket metadata (presigned URLs need this).
`--read --write` covers our PUT/GET/DELETE traffic.

### 1.4 Confirm reachability + auth from this dev machine

```bash
nc -zv <truenas-host> <garage-nodeport>   # already verified

# ListBuckets via aws-cli (any S3 client works):
AWS_ACCESS_KEY_ID='<key-id>' AWS_SECRET_ACCESS_KEY='<secret>' \
  aws --endpoint-url http://<truenas-host>:<garage-nodeport> s3 ls
# → should print "regamoment" (the new key only sees buckets it's allowed on)
```

If `nc` succeeds but `aws s3 ls` fails with a signature error, double-check
the key was granted bucket access in 1.3.

## Phase 2 — Data migration (Claude can execute once Phase 1 is verified)

The current R2 bucket (`regamoment`) contains:

- `jobs/<job_id>/...` — source videos, transcripts, exported clips
- `projects/<project_id>/...` — project assets (overlays, watermarks, audio)

We use `rclone` for the copy — it parallelizes, retries on failure, and
verifies sizes/checksums.

### 2.1 Configure rclone remotes

Edit `~/.config/rclone/rclone.conf` and add both remotes:

```ini
[r2]
type = s3
provider = Cloudflare
access_key_id = <current-R2-access-key>
secret_access_key = <current-R2-secret>
endpoint = https://a75ab15295d9bb9537b3f8a76479a08b.r2.cloudflarestorage.com
region = auto

[garage]
type = s3
provider = Other
access_key_id = <new-garage-key-id>
secret_access_key = <new-garage-secret>
endpoint = http://<truenas-host>:<garage-nodeport>
region = garage
force_path_style = true
```

### 2.2 Dry-run the sync

```bash
rclone sync r2:regamoment garage:regamoment \
  --progress --transfers 8 --checkers 16 --dry-run
```

Read the planned file list; confirm it matches what you expect (~all
`jobs/...` and `projects/...` keys).

### 2.3 Execute the sync

```bash
rclone sync r2:regamoment garage:regamoment \
  --progress --transfers 8 --checkers 16 \
  --log-file=/tmp/regato-r2-to-garage.log --log-level INFO
```

`sync` is one-way and will delete extras on the destination — but the
destination is empty, so this is equivalent to `copy` here. Using `sync` keeps
the option open to re-run idempotently as a verification step.

### 2.4 Verify byte counts

```bash
rclone size r2:regamoment
rclone size garage:regamoment
# → numbers should match exactly
```

If they don't match: re-run the sync (it's idempotent), then re-verify. Do
NOT proceed to 2.5 with a mismatch.

### 2.5 Spot-check a few files end-to-end

```bash
# Pick a known clip key from the DB:
PGPASSWORD='<truenas-pg-pwd>' psql -h <truenas-host> -U postgres -d regato \
  -c "SELECT export_key FROM clips WHERE export_key IS NOT NULL LIMIT 5;"

# Download both copies and diff:
rclone copyto r2:regamoment/<key>     /tmp/r2.bin
rclone copyto garage:regamoment/<key> /tmp/garage.bin
cmp /tmp/r2.bin /tmp/garage.bin       # silent = identical
rm /tmp/r2.bin /tmp/garage.bin
```

## Phase 3 — Cut over the app

### 3.1 Update `backend/.env`

```diff
-S3_REGION=auto
-S3_ACCESS_KEY=<r2-key>
-S3_SECRET_KEY=<r2-secret>
-S3_ENDPOINT_URL=https://a75ab15295d9bb9537b3f8a76479a08b.r2.cloudflarestorage.com
+S3_REGION=garage
+S3_ACCESS_KEY=<garage-key-id>
+S3_SECRET_KEY=<garage-secret>
+S3_ENDPOINT_URL=http://<truenas-host>:<garage-nodeport>
```

`S3_BUCKET=regamoment` and `STORAGE_BACKEND=s3` stay the same.

### 3.2 Recreate the backend container

```bash
docker compose down
docker compose up -d --build
docker compose ps                  # backend healthy
docker compose logs -f backend     # watch first request for any S3 errors
```

No `docker-compose.yml` edits needed — the backend reads everything from
`.env`.

### 3.3 End-to-end smoke test

```bash
curl -fsS http://localhost/api/health
```

Then in the browser:

1. Log in.
2. Open an existing job's detail page — the player should load (presigned
   URL now points at `<truenas-host>:<garage-nodeport>`; verify in DevTools → Network).
3. Download a clip from the library.
4. Run a fresh job (small YouTube URL or short upload). Confirm new uploads
   land in Garage:
   ```bash
   rclone ls garage:regamoment | tail -20
   ```

If any of these fail, jump to Rollback.

## Rollback (if anything goes wrong in Phase 3)

R2 still has all the original data — Phase 2 was a copy, not a move.

```bash
# 1. Restore the R2 values in backend/.env (git diff backend/.env, or grab
#    them from your password manager / R2 dashboard).
# 2. Recreate the container:
docker compose up -d --build
# 3. Verify the app is reading from R2 again (browser smoke test).
```

The path-style `Config` change in `storage.py` is harmless for R2, so no
code revert is needed.

## After-migration cleanup — DO NOT RUSH THIS

> **Lesson from `studyguide` postmortem (2026-05-06):** decommission steps
> shipped before the data migration was actually executed and verified caused
> irrecoverable data loss. Decommission must be an explicit, later, manual
> step — not a "tidy up after the migration" recipe that runs
> opportunistically.

**Hold for at least 7 days of stable operation on Garage before doing any of
the below.** During that window, R2 is your only verified backup of the
bucket contents, and the rclone sync is your transfer audit trail.

After 7+ days of green operation:

1. Verify Garage still has all the data (`rclone size garage:regamoment`
   matches the post-sync number).
2. Take a snapshot of the Garage dataset in TrueNAS.
3. *Then* — and only then — consider one of:
   - **Recommended:** leave the R2 bucket in place as offsite cold backup.
     R2's free tier is generous; cost is likely $0/month at personal scale.
   - `rclone purge r2:regamoment` and delete the R2 bucket via the
     Cloudflare dashboard. **Irreversible.** Only do this if you're
     comfortable that Garage + ZFS snapshots are sufficient backup.

The asymmetry of "$0 to keep" vs "permanent loss if Garage dies and you've
already deleted R2" makes the keep side obviously better.

## Optional hardening (do later)

- **Static IP / DHCP reservation** for the TrueNAS box — same caveat as the
  Postgres migration; `<truenas-host>` is currently a DHCP lease.
- **Ensure the Garage dataset is on the same periodic-snapshot schedule**
  studyguide already relies on. If the Garage app data lives under a
  dataset that doesn't have a snapshot task, add one (24 hourly + 14 daily +
  4 weekly is fine).
- **TLS in front of Garage.** Only relevant if you ever want to access
  Garage over the internet (e.g. via a tunnel). LAN plaintext is fine for
  dev.
- **Monitor disk usage** on the Garage dataset. Garage doesn't auto-prune;
  the cleanup that does happen comes from the app deleting clips/jobs.
