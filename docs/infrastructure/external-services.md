# External services

Everything outside the LAN that the system depends on, what breaks when each is down, and how each is authenticated.

## OpenAI API

The only paid API in the request path, and the only external dependency inside the pipeline itself.

Used for:
- **Segment analysis** (`services/analyzer.py`): given the transcript (or scene descriptions, or a story prompt), pick the segments that become clips. Uses structured outputs (`beta.chat.completions.parse`) with a Pydantic response model. Model from `OPENAI_MODEL`, default `gpt-5.4-nano`.
- **Social captions** and **translation**.
- **TTS** (`TTS_PROVIDER=openai`).

Operationally: calls run in the unbounded remote thread pool, never in the four-slot CPU pool, so a slow or hanging OpenAI call cannot starve encoding.
An OpenAI outage fails AI-mode jobs at the analyze stage; manual-mode jobs (user-picked segments) do not touch it.
Auth: `OPENAI_API_KEY` in the LXC `.env`.

## YouTube via yt-dlp

`services/downloader.py` uses the yt-dlp Python API to fetch source videos for URL-based jobs.
`noplaylist` is set so a watch link carrying `list=` fetches the one video it names; this matters beyond politeness, because the video id from `v=` becomes the job's `source_key`, and a wrong video would poison the shared transcript cache filed under that key.
Downloads run in the remote pool, and concurrent jobs about the same video share one download (`source_download.one_download`).
Optional `YTDLP_COOKIES_FROM_BROWSER` / `YTDLP_COOKIES_FILE` settings exist for age-gated or bot-checked videos.
YouTube throttling or bot checks are the most likely external failure for URL jobs; uploads are unaffected.

## Google OAuth

Login only, via Authlib (`auth.py`).
Google is contacted during the login redirect dance and never again; sessions live in the app's own Postgres and ride a `session_id` cookie for `SESSION_MAX_AGE_DAYS` (default 7).
A Google outage blocks new logins but no logged-in user and nothing in the pipeline.
Auth: `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`; the OAuth consent screen and redirect URIs are configured in Google Cloud Console for `regamoment.com`.
`ADMIN_EMAIL` is auto-promoted to admin at startup; everyone else starts `pending` until approved.

## Cloudflare

Two roles, both free-tier:
- **DNS** for `regamoment.com`.
- **Tunnel** carrying all public traffic to the origin, TLS terminated at the edge (see [networking.md](networking.md)).

The tunnel is dashboard-managed (token mode); its config is not in this repo.
A Cloudflare outage takes the site off the public internet, but the LAN address (`http://192.168.68.208`) keeps working from home.

## GitHub

- **Source and issues** (`sunggeunkim/regato`); issues and PRDs are managed with the `gh` CLI (see `docs/agents/issue-tracker.md`).
- **Actions** for tests, reviews and deploys (see [cicd.md](cicd.md)).
- **GHCR** hosts the two production images.

A GitHub outage blocks shipping but not the running app; the LXC only contacts GHCR during a deploy.

## Tailscale

The private network CI uses to SSH into the LXC; one OAuth client scoped to `tag:ci`, plus the LXC's own node (`regato.tailae83a9.ts.net`).
No user traffic and no app traffic; a Tailscale outage blocks deploys only.

## Blast radius summary

| Service down | What still works | What breaks |
|---|---|---|
| OpenAI | Uploads, manual jobs, viewing, editing, exports | AI/scene/story analysis, captions, TTS |
| YouTube | Everything about uploaded files | New URL-based jobs |
| Google OAuth | Every existing session | New logins |
| Cloudflare | LAN access | All public access |
| GitHub/GHCR | The running app | Deploys, reviews |
| Tailscale | The running app, public traffic | Deploys |
| TrueNAS (not external, but the comparison is instructive) | Nothing | Everything |
