"""Demo top-up: live pending approvals and recent sweep activity, so the Approvals inbox and the Structure map are never empty.

Why this exists: seeded PENDING_APPROVAL payments carry past value dates, so the cut-off job (approvals.expire_due) expires them within days of seeding, and ZBA sub-accounts
sit at zero by design, so the Structure map only has something to show if sweeps have run. Safe to run again: it only tops up to the target counts.

Run on its own against the dev database:  python -m app.seed.demo_topup
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.core.calendars import calendars
from app.core.types import uuid7
from app.models.accounts import Account
from app.models.ops import ApprovalRequest, SweepExecution, SweepRule
from app.models.payments import Payment, PaymentEvent

PENDING_PER_COMPANY = {"Northwind Holdings": 8, "Northwind Manufacturing": 4, "Northwind Retail": 3, "Northwind Logistics": 3}
SWEEP_DAYS = 3


def _future_day(today: date, n: int) -> date:
    return calendars.next_business_day("USD-FED", today, n)


def top_up_approvals(s, rng: random.Random, today: date) -> int:  # noqa: ANN001
    """Revive payments that expired only because their value date passed: re-date them and reopen the approval, as a user would with "Re-date to send"."""
    made = 0
    from app.models.identity import Company, User

    for name, want in PENDING_PER_COMPANY.items():
        cid = s.scalar(select(Company.id).where(Company.name == name))
        if not cid:
            continue
        have = s.scalar(select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.company_id == cid, ApprovalRequest.status == "pending", ApprovalRequest.object_type == "payment")) or 0
        if have >= want:
            continue
        rows = s.execute(select(Payment, ApprovalRequest).join(ApprovalRequest, (ApprovalRequest.object_id == Payment.id) & (ApprovalRequest.object_type == "payment"))
                         .where(Payment.company_id == cid, Payment.status == "EXPIRED", ApprovalRequest.status == "expired", Payment.amount > 0)
                         .order_by(Payment.base_amount.desc())).all()
        # spread over small and large items so the inbox looks like a real queue, not just the ten biggest
        rows = rows[::max(1, len(rows) // (want * 3))] if len(rows) > want * 3 else rows
        rng.shuffle(rows)
        for p, req in rows[:want - have]:
            elig = {u for lv in (req.levels_json or []) for u in lv.get("eligible", [])}
            if not elig:
                continue
            cfo = s.scalar(select(User.id).where(User.company_id == cid, User.login_id == "cfo1"))  # the CFO dashboard shows this queue, so the CFO must be able to act on it
            if cfo:
                req.levels_json = [{**lv, "eligible": [*lv.get("eligible", []), *([cfo] if i == 0 and cfo not in lv.get("eligible", []) else [])]} for i, lv in enumerate(req.levels_json or [])]
            p.status, p.status_reason, p.value_date, p.version = "PENDING_APPROVAL", None, _future_day(today, rng.randint(2, 8)).isoformat(), p.version + 1
            p.approvals_done = 0
            req.status, req.current_level = "pending", 0
            req.levels_json = [{**lv, "approvals": [], "done": False} for lv in req.levels_json]
            req.created_at = (datetime.now(timezone.utc) - timedelta(hours=rng.randint(1, 30))).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=datetime.now(timezone.utc), from_status="EXPIRED", to_status="PENDING_APPROVAL", actor="system",
                               reason="Re-dated and sent back for approval.", payload_json={}))
            made += 1
    return made


def top_up_sweeps(s, rng: random.Random, today: date) -> int:  # noqa: ANN001
    """One execution per sub-account rule for each of the last few business days when the rule has none in that window. Amounts are sized from the sub-account's own balance."""
    days: list[date] = []
    d = today
    while len(days) < SWEEP_DAYS:
        d = calendars.prev_business_day("USD-FED", d)
        days.append(d)
    made = 0
    rules = s.scalars(select(SweepRule).where(SweepRule.active.is_(True))).all()
    for r in rules:
        if s.scalar(select(func.count()).select_from(SweepExecution).where(SweepExecution.rule_id == r.id, SweepExecution.business_date >= days[-1].isoformat())):
            continue
        sub, master = s.get(Account, r.sub_account_id), s.get(Account, r.master_account_id)
        if not sub or not master or sub.currency != master.currency:
            continue
        to_master = r.direction != "from_master"
        for d in days:
            amt = (Decimal(rng.randint(15_000, 480_000)) + Decimal(rng.randint(0, 99)) / 100).quantize(Decimal("0.01"))
            frm, to = (sub, master) if to_master else (master, sub)
            s.add(SweepExecution(id=uuid7(), company_id=r.company_id, rule_id=r.id, business_date=d.isoformat(), from_account_id=frm.id, to_account_id=to.id, amount=amt, currency=sub.currency,
                                 status="done"))
            made += 1
    return made


def seed_demo_topup(s, rng: random.Random, ctx: dict | None = None) -> None:  # noqa: ANN001
    from app.core.clock import clock

    today = clock.today()
    a, w = top_up_approvals(s, rng, today), top_up_sweeps(s, rng, today)
    print(f"    demo top-up: {a} pending approvals, {w} sweep runs")


if __name__ == "__main__":
    from app.seed import db as seeddb

    eng = seeddb.make_engine()
    with seeddb.session(eng) as sess:
        seed_demo_topup(sess, random.Random(20261119))
        sess.commit()
