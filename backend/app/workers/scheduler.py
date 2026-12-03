"""APScheduler inside the API process (SPEC 4.2): cut-offs, recurring payments, sweeps, end of day, report schedules,
simulator ticks, webhook retries. Jobs are registered by the modules that own them via `register`."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.config import settings

log = logging.getLogger("etreasury.scheduler")
_scheduler: AsyncIOScheduler | None = None
_registry: list[tuple[str, Callable[[], Awaitable[None]], dict]] = []


def register(name: str, func: Callable[[], Awaitable[None]], **trigger) -> None:
    _registry.append((name, func, trigger))


def _wrap(name: str, func: Callable[[], Awaitable[None]]):
    async def run() -> None:
        try:
            await func()
        except Exception:  # noqa: BLE001
            log.exception("scheduled job failed: %s", name)
            from app.workers.jobs import record_failed_job

            await record_failed_job(name)

    return run


def start() -> None:
    global _scheduler
    if settings.disable_scheduler:
        return
    from app.workers import jobs  # noqa: F401  (registers jobs)

    _scheduler = AsyncIOScheduler(timezone=settings.bank_tz)
    for name, func, trigger in _registry:
        _scheduler.add_job(_wrap(name, func), id=name, replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=60, **trigger)
    _scheduler.start()


def stop() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)


def job_status() -> list[dict]:
    if not _scheduler:
        return []
    return [{"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None} for j in _scheduler.get_jobs()]

