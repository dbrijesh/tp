"""Fact providers (SAM-134): typed facts for policy and scorer evaluation. Each provider returns plain values (numbers, strings, booleans) so a policy never touches a model object."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.calendars import calendars
from app.core.clock import clock
from app.models.payments import Payee, Payment


async def payment_facts(s: AsyncSession, payments: list[Payment]) -> dict[str, dict]:
    """Facts for a batch of payments (one query for all the payees). `amount_base` is in whole base-currency units, never a float."""
    payee_ids = {p.payee_id for p in payments if p.payee_id}
    created = {i: c for i, c in (await s.execute(select(Payee.id, Payee.created_at).where(Payee.id.in_(payee_ids)))).all()} if payee_ids else {}
    today = clock.today()
    out: dict[str, dict] = {}
    for p in payments:
        c = created.get(p.payee_id)
        age = (today - c.date()).days if c else None
        amt = p.base_amount if p.base_amount is not None else p.amount
        cal = calendars.calendar_for(p.rail) if hasattr(calendars, "calendar_for") else "USD-FED"
        out[p.id] = {"rail": p.rail, "payment_type": p.payment_type, "amount": str(p.amount), "amount_base": int(Decimal(amt or 0)), "currency": p.currency, "payee_age_days": age,
                     "channel": p.entry_mode, "business_day": calendars.is_business_day(cal, p.created_at.date() if p.created_at else today), "same_day": bool(p.same_day_ach)}
    return out


def business_hours_fact(hour: int, d: date | None = None) -> bool:
    d = d or clock.today()
    return d.weekday() < 5 and 8 <= hour < 18
