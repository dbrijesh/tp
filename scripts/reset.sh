#!/usr/bin/env bash
# Wipe the database and files, migrate and seed again.
set -euo pipefail
cd "$(dirname "$0")/../backend"
./.venv/bin/python -m app.seed --reset --scale "${1:-small}"
