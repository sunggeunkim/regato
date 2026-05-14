---
name: TrueNAS shared infra for personal projects
description: Postgres + Garage S3 already running on TrueNAS at 192.168.68.205, shared across regato/studyguide. Garage's S3 API is on a TrueNAS NodePort, not 3900.
type: reference
originSessionId: ffcf65e5-4f33-4add-8275-00c14003fa5f
---
User runs a TrueNAS SCALE box at `192.168.68.205` that hosts shared
infrastructure for personal projects (currently `regato` and `studyguide`).
The model is "one shared instance per service, one bucket/database per
project" — same as the Postgres setup documented in
`regato/MIGRATE_DB_TO_TRUENAS.md`.

**Postgres** — port `5432`. Single instance, separate database per project
(`regato`, `studyguide`).

**Garage S3** — installed via TrueNAS Custom App. S3 API exposed on
**NodePort 30188**, NOT Garage's default `:3900`. TrueNAS k8s allocates
ports in 30000-32767 for app services, so any new TrueNAS-app integration
lives in that range — don't assume the upstream default port. Verify with
`nc -zv 192.168.68.205 <port>` before writing it into docs/configs.
Confirmed in studyguide's `.env`: `S3_ENDPOINT_URL=http://192.168.68.205:30188`.

**Storage code requirement**: clients of the shared Garage MUST set
boto3 path-style addressing (`Config(s3={"addressing_style": "path"})`).
Virtual-hosted style would put `<bucket>.192.168.68.205` in the Host
header, which doesn't resolve. Path-style is also fine for R2/AWS S3, so
it's safe to set unconditionally. Already enabled in regato
(`backend/app/services/storage.py`) and studyguide.

For new projects: add a bucket via `garage bucket create <name>` and a
scoped key via `garage key create + garage bucket allow --read --write
--owner <bucket> --key <name>`. No new app install needed.
