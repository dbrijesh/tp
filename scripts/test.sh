#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
./.venv/bin/python -m pytest tests -q "$@"
if [ -f "$ROOT/frontend/package.json" ]; then (cd "$ROOT/frontend" && npm run test --if-present); fi
