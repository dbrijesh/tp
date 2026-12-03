"""Scheduled and background job definitions. Modules append their jobs here as they are built."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.core.db import write_session
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.models.platform import Job
from app.workers.scheduler import register

log = logging.getLogger("etreasury.jobs")
_tasks: set[asyncio.Task] = set()


async def record_failed_job(name: str) -> None:
    async with write_session() as s:
        s.add(Job(id=uuid7(), kind=f"scheduled:{name}", status="failed", error="See server log for the stack trace", progress=0))


async def run_tracked(kind: str, fn: Callable[[Callable[[int], Awaitable[None]]], Awaitable[Any]], company_id: str | None = None,
                      user_id: str | None = None, payload: dict | None = None) -> str:
    """Run a long job as an asyncio task tracked in the `job` table with progress (SPEC 4.2)."""
    job_id = uuid7()
    async with write_session() as s:
        s.add(Job(id=job_id, kind=kind, company_id=company_id, user_id=user_id, status="queued", payload_json=payload or {}))

    async def progress(pct: int) -> None:
        async with write_session() as s:
            j = await s.get(Job, job_id)
            j.progress = pct
            j.status = "running"
        bus.publish("job.progress", {"company_id": company_id, "user_id": user_id, "job_id": job_id, "kind": kind, "progress": pct})

    async def runner() -> None:
        try:
            result = await fn(progress)
            async with write_session() as s:
                j = await s.get(Job, job_id)
                j.status, j.progress, j.result_json = "done", 100, result if isinstance(result, dict) else None
            bus.publish("job.progress", {"company_id": company_id, "user_id": user_id, "job_id": job_id, "kind": kind, "progress": 100, "status": "done"})
        except Exception as e:  # noqa: BLE001
            log.exception("job %s failed", kind)
            async with write_session() as s:
                j = await s.get(Job, job_id)
                j.status, j.error, j.attempts = "failed", str(e)[:390], (j.attempts or 0) + 1
            bus.publish("job.progress", {"company_id": company_id, "user_id": user_id, "job_id": job_id, "kind": kind, "status": "failed"})

    t = asyncio.create_task(runner())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return job_id


async def heartbeat() -> None:
    return None


register("heartbeat", heartbeat, trigger="interval", seconds=max(30, settings.simulator_tick_seconds))


async def webhook_retry() -> None:
    from app.domain.integrations import webhooks

    await webhooks.process_due()


register("webhook_retry", webhook_retry, trigger="interval", seconds=15)


async def sim_tick() -> None:
    """Dev: a handful of intraday postings every SIMULATOR_TICK_SECONDS (core banking simulator)."""
    from app.simulators import core_banking

    if settings.env != "dev":
        return
    async with write_session() as s:
        await core_banking.tick(s)


async def fx_tick() -> None:
    from app.simulators.fx import rates

    rates.tick()


async def eod_job() -> None:
    from app.core.calendars import calendars
    from app.core.clock import clock
    from app.simulators import core_banking

    if not calendars.is_business_day("USD-FED", clock.today()):
        return
    async with write_session() as s:
        await core_banking.end_of_day(s)


async def export_cleanup() -> None:
    from app.domain.exports import service as ex

    await ex.cleanup_expired()


async def hub_tick() -> None:
    from app.domain.payments import service as pay

    async with write_session() as s:
        await pay.hub_tick(s)


async def payments_housekeeping() -> None:
    """Scheduled payments, funds / cool-off holds, approval expiry, recurring generation."""
    from app.domain.approvals import service as appr
    from app.domain.payments import service as pay
    from app.domain.payments import templates_router

    async with write_session() as s:
        await pay.release_scheduled(s)
        await pay.recheck_holds(s)
        await appr.expire_due(s)
    await templates_router.recurring_job()


async def pospay_jobs() -> None:
    """Positive pay: deadline alerts, defaults at cut-off, stale marking, stop payment renewals."""
    from app.domain.pospay import service as pp

    async with write_session() as s:
        await pp.deadline_alerts(s)
        await pp.apply_defaults(s)


async def pospay_daily() -> None:
    from app.domain.pospay import service as pp

    async with write_session() as s:
        await pp.mark_stale(s)
        await pp.renew_and_expire_stops(s)


async def clearing_run() -> None:
    """Dev: the morning check presentment and periodic inbound ACH debits (check clearing / ACH inbound simulators)."""
    from app.simulators import check_clearing

    if settings.env != "dev":
        return
    async with write_session() as s:
        await check_clearing.daily_presentment(s, None, 12)
        await check_clearing.inbound_ach_run(s, None, 6)


async def report_schedules() -> None:
    from app.domain.reports.router import run_due_schedules

    async with write_session() as s:
        await run_due_schedules(s)


async def daily_feed_job() -> None:
    from app.domain.integrations.router import daily_feed

    async with write_session() as s:
        await daily_feed(s)


register("daily_feed", daily_feed_job, trigger="cron", day_of_week="mon-fri", hour=19, minute=0)
register("report_schedules", report_schedules, trigger="interval", seconds=60)
register("pospay_jobs", pospay_jobs, trigger="interval", seconds=60)
register("pospay_daily", pospay_daily, trigger="cron", hour=2, minute=10)
register("clearing_run", clearing_run, trigger="cron", day_of_week="mon-fri", hour=6, minute=30)
register("hub_tick", hub_tick, trigger="interval", seconds=5)
register("payments_housekeeping", payments_housekeeping, trigger="interval", seconds=60)
register("sim_tick", sim_tick, trigger="interval", seconds=max(30, settings.simulator_tick_seconds))
register("fx_tick", fx_tick, trigger="interval", seconds=60)
register("eod", eod_job, trigger="cron", day_of_week="mon-fri", hour=18, minute=30)
register("export_cleanup", export_cleanup, trigger="cron", hour=3, minute=15)

_ = (select, utcnow)


async def fileops_tick() -> None:
    """FileOps: poll inbound channels, run due batch jobs, update SLA states (FOPS-15..17)."""
    from app.core.db import write_session
    from app.fileops import service

    async with write_session() as s:
        await service.tick(s)


register("fileops_tick", fileops_tick, trigger="interval", seconds=60)


async def report_subscriptions_tick() -> None:
    """Reports: run due report subscriptions (RPT2-05)."""
    from app.core.db import write_session
    from app.reports import subscriptions

    async with write_session() as s:
        await subscriptions.tick(s)


register("report_subscriptions_tick", report_subscriptions_tick, trigger="interval", seconds=60)
