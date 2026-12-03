"""Synchronous engine used by the seeder (bulk inserts are much faster without the async layer)."""
from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.config import settings


def make_engine():
    eng = create_engine(f"sqlite:///{settings.db_path.as_posix()}", echo=False)

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi, _):  # noqa: ANN001
        cur = dbapi.cursor()
        for p in ("PRAGMA journal_mode=WAL", "PRAGMA synchronous=OFF", "PRAGMA foreign_keys=ON", "PRAGMA busy_timeout=5000",
                  "PRAGMA cache_size=-200000", "PRAGMA temp_store=MEMORY"):
            cur.execute(p)
        cur.close()

    return eng


def session(eng) -> Session:  # noqa: ANN001
    return Session(eng, expire_on_commit=False)
