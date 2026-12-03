"""SQLite engine, pragmas, single write lock / unit of work (SPEC 4.4)."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

settings.data_dir  # ensure folder exists

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=False)

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
    "PRAGMA cache_size=-200000",
    "PRAGMA temp_store=MEMORY",
)


@event.listens_for(engine.sync_engine, "connect")
def _set_pragmas(dbapi_conn, _record):  # noqa: ANN001
    cur = dbapi_conn.cursor()
    for p in PRAGMAS:
        cur.execute(p)
    cur.close()


class Base(DeclarativeBase):
    pass


SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

# One writer at a time (SPEC 4.4). Re-entrancy is avoided: a request holds the lock once.
WRITE_LOCK = asyncio.Lock()


@asynccontextmanager
async def write_session() -> AsyncIterator[AsyncSession]:
    """Unit of work for writers: background jobs, seed, simulators."""
    async with WRITE_LOCK:
        async with SessionLocal() as s:
            try:
                yield s
                await s.commit()
            except BaseException:
                await s.rollback()
                raise


@asynccontextmanager
async def read_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as s:
        yield s


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency. Non-GET requests take the write lock for their whole duration and commit on success."""
    if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path.endswith("/search") or getattr(
        request.state, "read_only", False
    ):
        async with read_session() as s:
            yield s
    else:
        async with write_session() as s:
            yield s


async def get_db_write() -> AsyncIterator[AsyncSession]:
    """For the few GET endpoints that record something as a side effect (mark as read, first-use defaults, expiry): always a committing writer."""
    async with write_session() as s:
        yield s


async def get_db_read(request: Request) -> AsyncIterator[AsyncSession]:
    async with read_session() as s:
        yield s


async def analyze() -> None:
    async with engine.begin() as conn:
        await conn.exec_driver_sql("ANALYZE")
