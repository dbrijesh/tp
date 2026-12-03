"""BJ-22: Daily Treasury Brief generation (AGT-04). One brief per company, for its first active user who may use reports and agents, so it is waiting at sign-in."""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.agents.impl  # noqa: F401
from app.agents import platform as P
from app.core.deps import build_ctx
from app.models.identity import Company, User

log = logging.getLogger("etreasury.agents")


async def job_daily_brief(s: AsyncSession, limit: int = 200) -> dict:
    if not await P.is_enabled(s, "AGT-04"):
        return {"briefs": 0, "skipped": "AGT-04 is switched off"}
    made = failed = 0
    for cid in (await s.scalars(select(Company.id).where(Company.parent_company_id.is_(None), Company.status == "active").limit(limit))).all():
        for uid in (await s.scalars(select(User.id).where(User.company_id == cid, User.status == "active", User.user_type == "client").order_by(User.login_id))).all():
            ctx = await build_ctx(s, uid)
            if not (ctx.has("assistant.use") and ctx.has("reports.run")):
                continue
            try:
                async with s.begin_nested():
                    await P.run_agent(s, ctx, "AGT-04", "Daily Treasury Brief", {}, trigger="schedule")
                made += 1
            except Exception:  # noqa: BLE001
                failed += 1
                log.exception("daily brief failed for company %s", cid)
            break
    return {"briefs": made, "failed": failed}
