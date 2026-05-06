# Migrate regato Postgres → TrueNAS SCALE

Move regato's database off the local docker `pgdata` volume and onto a shared
Postgres instance running as a TrueNAS SCALE app. Media files already live in
Cloudflare R2, so this is the last piece of state that's currently tied to
this dev machine's disk.

## Decisions baked in

- TrueNAS SCALE running the official Postgres app from the catalog (Linux,
  apps available).
- Single Postgres instance shared across personal apps. regato gets its own
  database. Future apps (e.g. studyguide-side) get their own database in the
  same instance — same 2 CPU / 4 GB resource pool.
- Resources: 2 CPU, 4096 MB allocated to the app. Plenty for multiple
  small personal-scale databases.
- TrueNAS host: `<truenas-host>`, Postgres exposed on `5432` (verified
  reachable from this dev machine via `nc -zv`).
- Credentials kept in `/home/sukim/regato/postgress_pwd.txt` (do not commit).

## Phase 1 — TrueNAS UI (you do this)

### 1.1 Create a dedicated dataset for the DB ✅ (assumed if app is using one)

Storage → Pools → your pool → Add Dataset:

- Name: `apps/postgres` (or wherever you keep app data — pick a name you'll
  recognize later)
- Compression: lz4 (default)
- Record size: leave default (16K is "more correct" for Postgres but the
  difference is negligible at personal scale)
- Atime: off (small perf win, irrelevant for DB workloads)

ZFS gives you a clean snapshot boundary for this dataset, so backups capture
only the DB.

### 1.2 Set up periodic snapshots on that dataset

Data Protection → Periodic Snapshot Tasks → Add:

- Dataset: the one from 1.1
- Schedule: hourly is a sensible default
- Retention: e.g. 24 hourly + 14 daily + 4 weekly

ZFS snapshots of a running Postgres are crash-consistent, not application-
consistent — Postgres treats restoring one as a recovery from power loss,
which it handles correctly. For belt-and-suspenders, layer a nightly
`pg_dump` (see "Optional hardening" at the bottom).

### 1.3 Install Postgres from the Apps catalog ✅ done

Apps → Discover → "postgres" (official catalog entry).

What you set during install:

- Postgres user (record it — used for connection string)
- Postgres password → saved to `postgress_pwd.txt`
- Database name → bootstrap database created on first init. Either:
  - Set to `regato` and create `studyguide` (etc.) later via SQL, **or**
  - Set to `postgres` and create both `regato` and `studyguide` later
  
  Both work — the chart only auto-creates and grants the bootstrap database
  to the default user; you can always `CREATE DATABASE` more later as the
  superuser.
- Port: `5432` (exposed on TrueNAS LAN IP)
- Storage: dataset from 1.1
- Resources: 2 CPU / 4096 MB ✅

### 1.4 Confirm reachability ✅ done

From this dev machine:

```bash
nc -zv <truenas-host> 5432
# → Connection to <truenas-host> 5432 port [tcp/postgresql] succeeded!
```

### 1.5 Confirm Postgres engine version (still TODO)

The "1.5.8" displayed in the TrueNAS app is the **chart** version, not the
Postgres engine. Need to know the engine to confirm compatibility with the
existing PG 16 dump (`/home/sukim/regato/regato_dump.sql`).

Two ways to check:

**A. UI:** Apps → Installed Applications → click the postgres app → look at
the container image tag (e.g. `postgres:15.8-alpine` or `postgres:16.4`).

**B. Query:** once you know the user/password, from this machine:

```bash
PGPASSWORD='<paste>' psql -h <truenas-host> -U <user> -d postgres \
  -c "SELECT version();"
```

| Engine | Compat with PG 16 dump |
|---|---|
| 16.x | ✅ trivial |
| 15.x | ✅ regato's schema doesn't use any PG-16-only features |
| 14 or older | ⚠️ would need to re-dump with `--compatible=14` or upgrade |

### 1.6 (Optional) Add a dedicated app role

If you want regato to log in with its own role rather than `postgres` super:

```sql
CREATE ROLE regato_app LOGIN PASSWORD '<pick-one>';
GRANT ALL PRIVILEGES ON DATABASE regato TO regato_app;
-- if the database doesn't exist yet:
-- CREATE DATABASE regato OWNER regato_app;
```

For a personal app this is a nice-to-have. Using `postgres` directly is fine.

## Phase 2 — On this machine (Claude can execute once Phase 1 is verified)

The following steps will be run from `/home/sukim/regato`. Claude needs:

- **Postgres username** (default `postgres`, or whatever you set)
- **Password** (from `postgress_pwd.txt` — paste it in chat or grant
  permission to read the file)
- **Bootstrap database name** (`regato`, `postgres`, or whatever you typed)

### 2.1 Verify engine version

```bash
PGPASSWORD='<password>' psql -h <truenas-host> -U <user> -d postgres \
  -c "SELECT version();"
```

### 2.2 Create the regato database (if not the bootstrap one)

```bash
PGPASSWORD='<password>' psql -h <truenas-host> -U <user> -d postgres \
  -c "CREATE DATABASE regato;"
```

Skip if you already set "regato" as the bootstrap database name in Phase 1.

### 2.3 Restore the existing dump

`/home/sukim/regato/regato_dump.sql` was created earlier (109 KB, 14 jobs /
51 clips / 7 users):

```bash
PGPASSWORD='<password>' psql -h <truenas-host> -U <user> -d regato \
  < /home/sukim/regato/regato_dump.sql
```

### 2.4 Verify row counts

```bash
PGPASSWORD='<password>' psql -h <truenas-host> -U <user> -d regato -c \
  "SELECT (SELECT count(*) FROM jobs) AS jobs,
          (SELECT count(*) FROM clips) AS clips,
          (SELECT count(*) FROM users) AS users;"
```

Expected: `14 | 51 | 7`.

### 2.5 Update `backend/.env`

Replace the `DATABASE_URL` line:

```
DATABASE_URL=postgresql+asyncpg://<user>:<password>@<truenas-host>:5432/regato
```

(No `?sslmode=require` needed for LAN. Add it if your TrueNAS Postgres app
enforces TLS.)

### 2.6 Update `docker-compose.yml`

Three edits:

1. **Remove the `db:` service block** (currently lines 2-15).
2. **Remove the `pgdata:` named volume entry** at the bottom of the file.
3. **In the `backend:` service**, drop:
   - `depends_on: { db: { condition: service_healthy } }`
   - The `DATABASE_URL` override under `environment:` (so the value from
     `.env` is used)

The `appdata` volume stays — it's the local working cache for media files
(re-fetched from R2 on demand, not state we care about).

### 2.7 Recreate containers

```bash
docker compose down                # stops the old db too
docker compose up -d --build       # backend now connects to TrueNAS
docker compose ps                  # backend healthy, no db service
```

### 2.8 End-to-end smoke test

```bash
curl -fsS http://localhost/api/health
```

Then open `http://localhost` in a browser, log in, confirm the existing 14
jobs / 51 clips / 7 users render correctly.

### 2.9 (After a few days of stable operation) free local disk

```bash
docker volume rm regato_pgdata
```

Don't do this immediately — keep the local volume around for a couple days
in case you need to roll back.

## Rollback (if anything goes wrong in Phase 2)

```bash
# 1. Restore the old DATABASE_URL line in backend/.env
# 2. Restore the docker-compose.yml edits (git can undo them)
# 3. Bring the local stack back up:
docker compose up -d --build
# The pgdata volume is untouched, so the old data is right where it was.
```

## Optional hardening (do later)

- **Static IP / DHCP reservation** for the TrueNAS box. `<truenas-host>`
  is currently a DHCP lease — if it ever changes, regato can't connect.
  Either pin the lease in the router's DHCP settings or set a static IP
  on TrueNAS. Or use mDNS hostname `truenas.local`.
- **Nightly `pg_dump` to a separate dataset** for application-consistent
  backups on top of ZFS snapshots:
  ```bash
  # on TrueNAS, as a Cron Job (System Settings → Advanced → Cron Jobs)
  pg_dump -h localhost -U postgres regato > /mnt/<pool>/backups/regato-$(date +%F).sql
  ```
- **Restrict pg_hba.conf** to only the dev machine's IP, instead of LAN.
  Optional — TrueNAS chart usually sets reasonable defaults.
- **Replication** of the snapshot dataset to another box / cloud target if
  you want offsite backups.

## Adding a second app's database later (e.g. studyguide-side)

Same instance, same resources, separate database — no new TrueNAS app needed:

```sql
CREATE DATABASE studyguide;
-- (optional) per-app role:
CREATE ROLE studyguide_app LOGIN PASSWORD '...';
GRANT ALL PRIVILEGES ON DATABASE studyguide TO studyguide_app;
```

That app's connection string differs only in the database name. The 2 CPU /
4 GB pool is shared, but for personal-scale workloads this is invisible.

Caveat for studyguide: it relies on Supabase Auth and Supabase Storage in
addition to Postgres. Moving the DB to TrueNAS doesn't replace those — it
would still talk to Supabase for auth and file uploads. Full self-hosting
is a separate, larger migration.
