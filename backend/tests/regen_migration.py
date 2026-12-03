"""Developer helper: regenerate the initial Alembic revision from the current models (python tests/regen_migration.py).
The initial revision is regenerated while the schema is still evolving; once released, add new revisions instead."""
import shutil
import subprocess
import sys
from pathlib import Path

from app.core.config import settings

root = Path(__file__).resolve().parents[1]
vdir = root / "alembic" / "versions"
mig = vdir / "0001_initial_schema.py"
mig.unlink(missing_ok=True)
for sfx in ("", "-wal", "-shm"):
    Path(str(settings.db_path) + sfx).unlink(missing_ok=True)
later = [f for f in vdir.glob("0*.py") if not f.name.startswith("0001")]
hold = root / "alembic" / "_hold"
hold.mkdir(exist_ok=True)
for f in later:  # later revisions depend on 0001, so park them while it is regenerated
    shutil.move(str(f), hold / f.name)
try:
    r = subprocess.run([sys.executable, "-m", "alembic", "revision", "--autogenerate", "-m", "initial schema", "--rev-id", "0001"], cwd=root, capture_output=True, text=True)
    print(r.stdout[-300:], r.stderr[-500:])
finally:
    for f in hold.glob("0*.py"):
        shutil.move(str(f), vdir / f.name)
    shutil.rmtree(hold, ignore_errors=True)
