# CI/CD

Everything ships through GitHub Actions; nothing is ever built or edited on the production host by hand.
The design is push-based: CI builds images, pushes them to a registry, then SSHes to the box and tells it to pull.
The alternative (a self-hosted runner inside the LXC) was rejected on purpose: a compromised CI should at worst be able to publish a bad image, not own the host.

## The workflows

Four workflows in `.github/workflows/`:

**`tests.yml`** runs on every pull request and is also called by the deploy workflow.
Two jobs:
- `backend`: Python 3.11 (same as the production image) via uv, a real ffmpeg installed on the runner (several tests check real encode output, e.g. the faststart box order), then `uv run pytest tests/`. Tests run against SQLite in-memory, never Postgres, and never load real Whisper models.
- `frontend`: Node 22, `npm ci`, `npm run build`, then `npm test` (Vitest). The test step deliberately does not use `--if-present`, so deleting the suite fails the build instead of greening it.
Superseded PR runs are cancelled, but a run called by deploy never is, because cancelling it would cancel the deploy.
Checkout uses `persist-credentials: false` since both jobs execute repository code.

**`deploy.yml`** runs on push to master (and manual dispatch), with three chained jobs:

1. **test** — calls `tests.yml`. A red suite stops here; nothing gets built.
2. **build** — builds both Docker images with buildx (GitHub Actions layer cache per image) and pushes to GHCR as `ghcr.io/sunggeunkim/regato-{backend,frontend}`, tagged both `sha-<short7>` and `latest`.
3. **deploy** — joins the tailnet (Tailscale GitHub Action with an OAuth client, tag `tag:ci`), loads the SSH key, trusts the host key, `scp`s `docker-compose.prod.yml` to `/opt/regato/`, then over SSH runs `pull` and `up -d --remove-orphans` with `IMAGE_TAG=sha-<short7>`, prunes old images, and finally polls `http://localhost/api/health` for up to 60 s. On failure it dumps the last 100 compose log lines and fails the run.

Deploys are serialised (`concurrency: deploy-<ref>`, no cancel-in-progress), so two quick merges deploy in order rather than racing.

**`claude-code-review.yml`** and **`claude.yml`** run the automated review; see below.

## Images and tags

- Registry: GHCR, under `sunggeunkim`.
- Every master push produces an immutable `sha-<short7>` tag and moves `latest`.
- Production runs pinned sha tags (CI passes `IMAGE_TAG` explicitly); `latest` exists for convenience but the compose default to it is a known trap when running compose by hand (see [production-host.md](production-host.md)).
- **Rollback** is redeploying an old tag on the LXC: `IMAGE_TAG=sha-abc1234 docker compose -f docker-compose.prod.yml up -d`. Note schema changes are additive-only and applied at app startup, so an older image runs fine against a newer schema.

## Secrets

Two disjoint sets, deliberately:

- **GitHub Actions secrets** are deploy plumbing only: `TS_OAUTH_CLIENT_ID`/`TS_OAUTH_SECRET` (tailnet), `LXC_SSH_PRIVATE_KEY`, `LXC_HOST` (`regato.tailae83a9.ts.net`), `LXC_USER` (`deploy`). CI never sees an application secret.
- **Application secrets** live only in `/opt/regato/.env` on the LXC, created once during setup and never touched by CI.

## Reviews and merge gates

Every pull request gets, in parallel with the Tests workflow:

- **CodeRabbit** review.
- **`claude-review`**, the Claude Code review action. A green check means the review ran, not that it found nothing; `.github/scripts/assert_review_ran.py` fails the job if a session ends with subagents still running. One known skip: PRs that edit `claude-code-review.yml` itself cannot exercise the changed review, so land review changes on their own.
- The **no-mistakes** gate.

House rules that matter for anyone (or any agent) merging: address every review comment and reply saying what was done, including declines with reasons; read the replies to your replies (CodeRabbit answers back); verify a reply actually posted instead of trusting a silenced `gh api` call.

## The path of a change, end to end

1. Branch, PR. Tests + CodeRabbit + claude-review run.
2. Merge to master. `deploy.yml` starts: tests again on the merge commit, then build, then deploy.
3. Roughly ten minutes after merge, the LXC is running the new sha and the health check has confirmed it.
4. If anything fails before the deploy job, production is untouched; if the health check fails after `up -d`, the run is red and the fix is a rollback or a follow-up push.
