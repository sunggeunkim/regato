# Database

The primary data store is PostgreSQL, running as a TrueNAS SCALE catalog app and shared by Sung's personal projects, with one database per project.
The app talks to it with async SQLAlchemy over asyncpg.

## Where it runs

- Host: TrueNAS at `192.168.68.205`, port `5432`.
- One shared Postgres instance (2 CPU / 4 GB allocated to the app); regato has its own database, other projects get their own in the same instance.
- Connection string in `DATABASE_URL`, e.g. `postgresql+asyncpg://user:pass@192.168.68.205:5432/regato`.
- Credentials live in the LXC's `/opt/regato/.env` and locally in `/home/sukim/regato/postgress_pwd.txt`; neither is committed.
- Setup and migration history: `MIGRATE_DB_TO_TRUENAS.md` at the repo root.

## Backups

The Postgres app's dataset gets periodic ZFS snapshots on TrueNAS.
A ZFS snapshot of a running Postgres is crash-consistent, not application-consistent: restoring one looks to Postgres like recovery from power loss, which it handles correctly.
A nightly `pg_dump` can be layered on top for belt and suspenders (described in `MIGRATE_DB_TO_TRUENAS.md`).

## What lives in it

All ORM models are in `backend/app/db_models.py`: `Tenant`, `TenantMembership`, `User`, `Session`, `Project`, `JobRecord`, `ClipRecord`, `TranscriptRecord`, `Tag`, and more.
Everything except media bytes: users and sessions, tenants and memberships, projects, jobs (including large TEXT columns like `scene_data`, which runs to hundreds of KB on a long video), clips and their exports, transcript records, tags.
The media files themselves live in the object store (see [object-storage.md](object-storage.md)); the database holds the names and metadata that point at them.

## Connection pooling

`database.py` owns the pool, and its size is a deliberate decision, not a default.
A job page fans out into ~20 concurrent requests (one per clip card poster), and each needs a connection for the length of its session lookup.
SQLAlchemy's default pool of five forces the rest into overflow connections that are opened and thrown away per burst, at ~30 ms of handshake against a sub-millisecond query.
So `DB_POOL_SIZE` defaults to the page fan-out (20) and `DB_MAX_OVERFLOW` (10) is headroom, not the working width.
SQLite (the test database) rejects these options, so they are only applied to Postgres.

The other half of pooling is giving connections back.
Handlers that answer with a stream (SSE progress, file downloads, the export zip) would otherwise hold their connection, idle in an open transaction, for the whole life of the response, which for the progress channel is the length of the pipeline run and also pins Postgres's oldest snapshot so vacuum cannot reclaim rows.
Those nine handlers release the session as their last database act (`release_session`) and stream owning nothing.
`test_db_pool.py` and `test_streamed_response_sessions.py` pin both halves.

## Schema management: no Alembic

There are no migration files.
On every startup, `main.py`:

1. Runs `Base.metadata.create_all` (creates missing tables).
2. Runs a hand-maintained list of `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` statements, so an existing database gains columns added since it was created.
3. Runs `create_missing_indexes`, which issues `CREATE INDEX IF NOT EXISTS` for every index the models declare.

Step 3 exists because `create_all` only builds indexes alongside a table it is creating, so an index added to a model later never reaches a deployed database.
Generating the statements from the model metadata means the list cannot drift from `db_models.py`.
Index builds lock the table against writes, which is acceptable exactly because this runs once at startup, before the app serves.

The practical consequence for operations: deploying a schema change is just deploying the new image; there is no migration step to run, and rolling back the image does not roll back added columns (they are additive and nullable or defaulted by construction).

## Indexing policy

Postgres indexes primary keys and unique constraints and nothing else; a plain foreign key gets no index.
`db_models.index_foreign_keys` applies the rule "every foreign-key column is indexed" to the metadata once, skipping columns that already lead a primary key or unique constraint.
This is a rule rather than per-column declarations so that a table added later cannot arrive with the same hole unnoticed.
`jobs.created_at` is additionally indexed because every job list orders by it.
`test_schema_indexes.py` pins the rule and checks the planner actually uses the indexes for the hot queries.

## How the app reads it

Data access goes through repository modules (`job_repository.py`, `clip_repository.py`, `project_repository.py`, `tenant_repository.py`, `transcript_repository.py`); they flush, and callers own the transaction boundary.
The distinctive pattern is purpose-shaped fetches: a job can be loaded nine different ways (full graph, listing row, access row, caption row, scene row, config row, clip-owner row, status row, prompt row), each carrying exactly the columns its use case reads, and reading anything else off a restricted row raises.
This exists because the whole-graph fetch drags `scene_data` (hundreds of KB) and six queries into requests that need three columns for a yes/no access decision.
The full catalogue with measurements is in `CLAUDE.md`; the enforcement is AST-walking tests, so a handler that over-reads fails the suite.

## Tests use SQLite, not Postgres

The test suite substitutes SQLite in-memory via aiosqlite (`conftest.py` overrides `DATABASE_URL` and `get_db`).
Two consequences worth knowing:

- The in-memory database is served through one shared connection (`StaticPool`), so two concurrent pipeline runs share a transaction and can roll back each other's writes; tests that run concurrent pipelines use the `runs_db` per-test file fixture instead.
- SQLite does not enforce foreign keys unless asked, which is why `delete_job` removes tag links explicitly rather than trusting `ON DELETE CASCADE`.

Anything that genuinely depends on Postgres behavior (pool width, planner index usage) is tested by building a real Postgres engine configuration or asserting on the SQL shape.
