"""Batch jobs added by the bank admin spec (section 9.2). Each handler takes a write session and returns small counts. The job YAML under app/fileops/jobs/ sets the schedule;
the FileOps runner finds the handler here. Handlers hold no state of their own, so a rerun is safe."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import utcnow
from app.models.identity import Company


async def bj_36(s: AsyncSession) -> dict:
    """Client health scores and next best product suggestions for every active company."""
    from app.health import service as hs

    ids = (await s.scalars(select(Company.id).where(Company.status == "active"))).all()
    for cid in ids:
        await hs.compute(s, cid)
        await hs.refresh_suggestions(s, cid)
    return {"companies": len(ids)}


async def bj_37(s: AsyncSession) -> dict:
    """Hierarchy dormancy: company nodes with no sign-in and no payment for 180 days become dormant."""
    from app.hierarchy import service as hier

    return {"dormant": len(await hier.mark_dormant(s, None, 180))}


async def bj_38(s: AsyncSession) -> dict:
    """Nightly staff access scan: orphaned, dormant, excess, toxic and expired training; orphan auto-disable; escalation and revoke; expired elevations."""
    from app.identity2 import service as ident

    out = await ident.scan_access(s)
    expired = await ident.expire_elevations(s)
    disabled = await ident.auto_disable_orphans(s)
    esc = await ident.escalate_and_revoke(s)
    return {**{f"opened_{k}": v for k, v in out.items()}, "elevations_expired": expired, "orphans_disabled": disabled, **esc}


async def bj_47(s: AsyncSession) -> dict:
    """Session intelligence housekeeping: step-ups that ran out are removed, and signals older than 90 days are dropped from the live tables (the audit chain keeps the actions)."""
    from datetime import timedelta

    from sqlalchemy import delete

    from app.models.identity2 import StepUp
    from app.models.session_intel import SessionSignal

    a = await s.execute(delete(StepUp).where(StepUp.expires_at < utcnow() - timedelta(hours=1)))
    b = await s.execute(delete(SessionSignal).where(SessionSignal.at < utcnow() - timedelta(days=90)))
    return {"step_ups_removed": a.rowcount or 0, "signals_removed": b.rowcount or 0}


HANDLERS = {"BJ-36": bj_36, "BJ-37": bj_37, "BJ-38": bj_38, "BJ-47": bj_47}


async def bj_40(s: AsyncSession) -> dict:
    """Flow monitor, every five minutes: apply calendar changes that are due, read payment events as flow hops, detect anomalies, stuck items, SLA risk and partner faults, group alerts into incidents, run the steps policy allows."""
    from app.aiops import service as aiops
    from app.calendar_admin import service as cal
    from app.core.calendars import calendars

    await calendars.load(s)
    applied = await cal.apply_due(s)
    out = await aiops.detect(s)
    return {"calendar_changes_applied": applied, **out}
HANDLERS["BJ-40"] = bj_40


async def bj_46(s: AsyncSession) -> dict:
    """Alert engine, every five minutes: read new events, create alerts, release held ones after quiet hours, retry failed sends with backoff, and send digests."""
    from app.alerts import service as al

    return await al.process(s)


HANDLERS["BJ-46"] = bj_46


async def bj_41(s: AsyncSession) -> dict:
    """Usage counters, nightly: recount this month (and last month for the first days of a month) from payments and users, and start plan changes that fall due today."""
    from datetime import timedelta

    from app.core.types import utcnow
    from app.pricing import service as pr

    now = utcnow()
    out = await pr.rebuild_usage(s, now.strftime("%Y-%m"))
    if now.day <= 3:
        pr_period = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        out["previous"] = await pr.rebuild_usage(s, pr_period)
    out["plan_changes_applied"] = await pr.apply_due(s)
    return out


HANDLERS["BJ-41"] = bj_41


async def bj_39(s: AsyncSession) -> dict:
    """Campaign delivery, every five minutes: start approved campaigns, expire finished ones, send push, email, SMS and inbox messages in batches, and count conversions."""
    from app.engage import service as eg

    return await eg.run(s)


HANDLERS["BJ-39"] = bj_39


async def bj_42(s: AsyncSession) -> dict:
    """Weekly: write the flag evaluation counts, and list the flags past their expiry or not used for 30 days. The owner of each is told through an alert."""
    from app.flags import service as fl

    n = await fl.flush_counts(s)
    stale = await fl.stale(s)
    return {"counts_written": n, "stale": [x["key"] for x in stale]}


HANDLERS["BJ-42"] = bj_42


async def bj_43(s: AsyncSession) -> dict:
    """Daily: a dry retention run, so the data map and the next real run show what would go. A real run needs a second person and is started from the data map."""
    from app.flags import service as fl
    from app.retention import service as rt

    r = await rt.request_run(s, None, "dry", None, "schedule")
    adv = await fl.advance(s, None)  # staged rollouts move on, or pause, on the same pass
    return {"run": r.id, "total": r.total, "rollouts": adv}


HANDLERS["BJ-43"] = bj_43


async def bj_44(s: AsyncSession) -> dict:
    """Daily: seal the audit chain up to now and write the seal to the export folder (write-once storage stands behind it in production)."""
    from app.compliance import service as co

    return await co.daily_seal(s, None)


HANDLERS["BJ-44"] = bj_44


async def bj_45(s: AsyncSession) -> dict:
    """Daily: run every control test. A failure opens a control exception and an audit entry; a pass closes it."""
    from app.compliance import service as co

    res = await co.run_tests(s, None)
    return {"tests": len(res), "failed": [r["test"] for r in res if not r["passed"]]}


HANDLERS["BJ-45"] = bj_45
