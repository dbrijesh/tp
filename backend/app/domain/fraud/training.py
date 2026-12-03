"""Train/retrain fraud models from each company's payment history (BO-13)."""
from __future__ import annotations

import asyncio
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.domain.fraud import ml
from app.models.identity import Company
from app.models.payments import Payee, Payment

RAIL_OK = ("COMPLETED", "TRANSMITTED", "ACKNOWLEDGED")


async def company_rows(s: AsyncSession, company_id: str, limit: int = 3000) -> list[list[float]]:
    import math

    pays = (await s.scalars(select(Payment).where(Payment.company_id == company_id, Payment.status.in_(RAIL_OK)).order_by(Payment.created_at.desc()).limit(limit))).all()
    if not pays:
        return []
    logs = [math.log1p(float(p.base_amount or 0)) for p in pays]
    mean = sum(logs) / len(logs)
    std = (sum((x - mean) ** 2 for x in logs) / len(logs)) ** 0.5 or 1.0
    created = {x.id: x.created_at for x in (await s.scalars(select(Payee).where(Payee.company_id == company_id))).all()}
    out = []
    for p in pays:
        pc = created.get(p.payee_id)
        age = (p.created_at - pc).days if pc and p.created_at else 365
        out.append(ml.feature_vector(float(p.base_amount or 0), mean, std, p.created_at.hour if p.created_at else 12, p.created_at.weekday() if p.created_at else 1, p.rail, max(age, 0), p.international, 365, False, 0))
    return out


async def train_all(s: AsyncSession, company_id: str | None = None) -> dict:
    """Retrain on a worker thread so the event loop stays responsive."""
    comps = [await s.get(Company, company_id)] if company_id else list((await s.scalars(select(Company).where(Company.parent_company_id.is_(None)))).all())
    res: dict = {"companies": {}}
    if not company_id:
        res["global"] = await asyncio.to_thread(ml.train_global)
    for c in comps:
        if c is None:
            continue
        rows = await company_rows(s, c.id)
        res["companies"][c.short_code] = await asyncio.to_thread(ml.train_company, c.id, rows)
    res["trained_on"] = clock.today().isoformat()
    _ = date
    return res
