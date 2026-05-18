#!/usr/bin/env bash
# Local dev runner. Starts backend (FastAPI on :8000) and frontend (Vite on
# :5173) together. Ctrl+C tears both down.
#
# Env loading order (later wins):
#   1. backend/.env       — committed defaults (currently points at prod
#                           TrueNAS Postgres + Garage)
#   2. backend/.env.local — your local overrides (gitignored). Put a local
#                           DATABASE_URL / S3_BUCKET / DATA_DIR here so dev
#                           doesn't touch production data.
#
# Mechanism: sourcing .env.local with `set -a` exports its keys as process env
# vars, which pydantic_settings reads at higher priority than .env. No code
# change required.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

# --- Env overrides ---------------------------------------------------------

if [[ -f "$ROOT/backend/.env.local" ]]; then
  echo "loading overrides from backend/.env.local"
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/backend/.env.local"
  set +a
else
  cat >&2 <<EOF
Missing $ROOT/backend/.env.local

Copy the example and fill in your local DATABASE_URL / S3_BUCKET / DATA_DIR:
    cp backend/.env.local.example backend/.env.local
    \$EDITOR backend/.env.local

Then re-run ./start.sh.
EOF
  exit 1
fi

# --- Teardown --------------------------------------------------------------

cleanup() {
  trap - INT TERM EXIT
  echo
  echo "shutting down…"
  if [[ -n "${BACKEND_PID:-}" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
  if [[ -n "${FRONTEND_PID:-}" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
  wait 2>/dev/null || true
}
trap cleanup INT TERM EXIT

# --- Backend ---------------------------------------------------------------

(
  cd "$ROOT/backend"
  exec uv run uvicorn app.main:app --reload \
       --host 0.0.0.0 --port "${BACKEND_PORT}"
) &
BACKEND_PID=$!

# --- Frontend --------------------------------------------------------------

(
  cd "$ROOT/frontend"
  exec npm run dev -- --port "${FRONTEND_PORT}"
) &
FRONTEND_PID=$!

echo
echo "  backend  → http://localhost:${BACKEND_PORT}    (pid $BACKEND_PID)"
echo "  frontend → http://localhost:${FRONTEND_PORT}    (pid $FRONTEND_PID)"
echo "  Ctrl+C to stop both"
echo

# If either child exits, bring the other down too.
wait -n "$BACKEND_PID" "$FRONTEND_PID"
