#!/usr/bin/env bash
# Start backend and frontend together. Ctrl+C stops both.
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
"$D/dev-backend.sh" & BE=$!
"$D/dev-frontend.sh" & FE=$!
trap 'kill $BE $FE 2>/dev/null || true' EXIT INT TERM
echo "Backend  http://localhost:8000   (API docs /docs)"
echo "Frontend http://localhost:5173   (demo logins: README.md)"
wait
