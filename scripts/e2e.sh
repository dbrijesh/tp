#!/usr/bin/env bash
# Playwright end-to-end suite against a freshly seeded demo on port 8010 with a throw-away database.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export DATABASE_URL="sqlite+aiosqlite:///$ROOT/backend/data/e2e.db"
export DISABLE_SCHEDULER=1
export LOGIN_IP_LIMIT=100000   # the browser suite signs in many times from one address
cd "$ROOT/backend"
./.venv/bin/python -m app.seed --reset --scale small
./.venv/bin/python -m uvicorn app.main:app --port 8010 & BE=$!
trap 'kill $BE 2>/dev/null || true' EXIT
cd "$ROOT/frontend"
E2E_API=http://127.0.0.1:8010 npx playwright test "$@"
