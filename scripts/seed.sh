#!/usr/bin/env bash
# Seed the demo world. Usage: scripts/seed.sh [small|medium|large] [--reset]
set -euo pipefail
cd "$(dirname "$0")/../backend"
SCALE="${1:-small}"; shift || true
./.venv/bin/python -m app.seed --scale "$SCALE" "$@"
