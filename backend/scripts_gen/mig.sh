#!/bin/sh
# usage: scripts_gen/mig.sh <rev-id> "<message>"  -- autogenerate a new Alembic revision against a scratch database at head
cd "$(dirname "$0")/.." || exit 1
export DATABASE_URL="sqlite+aiosqlite:///$(pwd -W)/data/mig_tmp.db"
rm -f data/mig_tmp.db*
.venv/Scripts/python.exe -m alembic upgrade head >/dev/null 2>&1
.venv/Scripts/python.exe -m alembic revision --autogenerate -m "$2" --rev-id "$1" 2>&1 | tail -3
rm -f data/mig_tmp.db*
