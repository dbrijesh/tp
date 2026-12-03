#!/usr/bin/env bash
# Online backup of the SQLite database and uploaded files into backups/<timestamp>.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/backups/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST"
cd "$ROOT/backend"
./.venv/bin/python -c "import sqlite3,sys; s=sqlite3.connect('data/etreasury.db'); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" "$DEST/etreasury.db"
[ -d data/files ] && cp -r data/files "$DEST/files"
echo "Backup written to $DEST"
