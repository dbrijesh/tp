#!/usr/bin/env sh
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/backend/.venv/bin/python" "$ROOT/scripts/ai_bakeoff.py" "$@"
