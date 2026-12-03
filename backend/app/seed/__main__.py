"""python -m app.seed --scale small|medium|large [--reset]  (SPEC 4.3, 11)"""
from __future__ import annotations

import argparse
import random
import time
from pathlib import Path

from sqlalchemy import func, select, text

from app.core.config import BACKEND_DIR, settings
from app.models.identity import Bank
from app.seed import db as seeddb

SCALES = {"small": 1.0, "medium": 5.0, "large": 15.0}
STEPS: list[tuple[str, str]] = []  # filled lazily so modules can be added phase by phase


def run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(cfg, "head")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", default=settings.seed_scale, choices=list(SCALES))
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    if args.reset:
        for suffix in ("", "-wal", "-shm"):
            Path(str(settings.db_path) + suffix).unlink(missing_ok=True)
        run_migrations()
    eng = seeddb.make_engine()
    with seeddb.session(eng) as s:
        try:
            exists = s.scalar(select(func.count()).select_from(Bank))
        except Exception:  # noqa: BLE001
            print("Database is not migrated. Run scripts/migrate first.")
            raise SystemExit(1) from None
        if exists:
            print("Database already seeded. Use --reset to rebuild.")
            return
    rng = random.Random(20261002)  # fixed seed: repeatable demo
    scale = SCALES[args.scale]
    from app.seed import orchestrate

    orchestrate.run(eng, rng, scale)
    with eng.connect() as conn:
        conn.execute(text("ANALYZE"))
        conn.commit()
    print(f"Seed complete ({args.scale}) in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
