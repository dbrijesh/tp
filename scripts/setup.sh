#!/usr/bin/env bash
# One-time setup (macOS/Linux): backend virtualenv + dependencies, frontend packages.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
PY=""
for c in python3.14 python3.13 python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)'; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.12 or newer is required."; exit 1; }
echo "Using $PY"
[ -d .venv ] || "$PY" -m venv .venv
./.venv/bin/python -m pip install --upgrade pip >/dev/null
./.venv/bin/python -m pip install -e ".[dev]"
[ -f .env ] || { [ -f ../.env.example ] && cp ../.env.example .env || true; }
if [ -f "$ROOT/frontend/package.json" ]; then (cd "$ROOT/frontend" && npm install); fi
echo "Setup complete. Next: scripts/migrate.sh, scripts/seed.sh, scripts/dev.sh"
