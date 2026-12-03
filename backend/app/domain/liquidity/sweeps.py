"""Sweeps (LIQ-02/03/06): ZBA, target, threshold, bi-directional, loan, investment. Executes in the EOD batch and posts both legs."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import uuid7
from app.models.accounts import Account, AccountBalance
from app.models.ops import SweepExecution, SweepRule, SweepStructure
from app.simulators import core_banking

RULE_TYPES = ["zba", "target", "threshold", "loan", "investment"]
DIRECTIONS = ["to_master", "from_master", "both"]
STRUCTURE_TYPES = ["zba", "target", "concentration", "loan", "investment", "mixed"]


async def _bal(s: AsyncSession, aid: str) -> AccountBalance:
    return await s.get(AccountBalance, aid)


def _plan(rule: SweepRule, sub_bal: Decimal, master_bal: Decimal, master_od: Decimal) -> tuple[str, Decimal] | None:
    """Return ("to_master"|"from_master", amount) or None. sub_bal is the sub's available balance."""
    target = rule.target or Decimal(0)
    thr = rule.threshold or Decimal(0)
    d = rule.direction
    if rule.type == "zba":
        target = Decimal(0)
    if rule.type == "threshold":
        excess = sub_bal - thr
        if excess > 0 and d in ("to_master", "both"):
            return "to_master", excess
        return None
    excess = sub_bal - target
    if excess > 0 and d in ("to_master", "both"):
        return "to_master", excess
    if excess < 0 and d in ("from_master", "both"):
        need = -excess
        return "from_master", min(need, max(master_bal + master_od, Decimal(0)))
    return None


async def run_rule(s: AsyncSession, rule: SweepRule, d: date) -> SweepExecution | None:
    sub = await s.get(Account, rule.sub_account_id)
    master = await s.get(Account, rule.master_account_id)
    if sub is None or master is None or sub.status != "open" or master.status != "open":
        return None
    sb, mb = await _bal(s, sub.id), await _bal(s, master.id)
    plan = _plan(rule, sb.current_available, mb.current_available, master.overdraft_limit or Decimal(0))
    if plan is None or plan[1] <= 0:
        return None
    direction, amount = plan
    if sub.currency != master.currency:
        return None  # multi-currency sweeps are shown in notional pooling instead
    frm, to = (sub, master) if direction == "to_master" else (master, sub)
    zba = rule.type == "zba"
    kind = {"loan": "loan", "investment": "investment"}.get(rule.type, "sweep")
    dbai, cbai = ("532", "232") if zba else ("533", "233") if direction == "to_master" else ("501", "201")
    if rule.type == "investment":
        dbai, cbai = ("551", "201") if direction == "to_master" else ("501", "201")
    if rule.type == "loan":
        dbai, cbai = ("555", "171") if direction == "to_master" else ("501", "171")
    ref = f"SWP{d:%y%m%d}{rule.id[-5:]}"
    await core_banking.post(s, account_id=frm.id, dc="D", amount=amount, rail="sweep", bai_code=dbai, description=f"{rule.type.upper()} SWEEP TO {to.nickname or to.account_number_last4}", category="Sweep",
                            posted_date=d, customer_ref=ref, notify=False)
    await core_banking.post(s, account_id=to.id, dc="C", amount=amount, rail="sweep", bai_code=cbai, description=f"{rule.type.upper()} SWEEP FROM {frm.nickname or frm.account_number_last4}", category="Sweep",
                            posted_date=d, customer_ref=ref, notify=False)
    for a in (frm, to):  # sweeps run after the roll, so the new day opens on the post-sweep balance
        b = await _bal(s, a.id)
        b.closing_ledger, b.opening_ledger, b.closing_available, b.opening_available = b.current_ledger, b.current_ledger, b.current_available, b.current_available
    ex = SweepExecution(id=uuid7(), company_id=master.company_id, rule_id=rule.id, business_date=d.isoformat(), from_account_id=frm.id, to_account_id=to.id, amount=amount, currency=frm.currency, status="done")
    s.add(ex)
    return ex


async def run_all(s: AsyncSession, d: date, company_ids: list[str] | None = None) -> dict:
    stmt = select(SweepRule).where(SweepRule.active.is_(True))
    if company_ids:
        stmt = stmt.where(SweepRule.company_id.in_(company_ids))
    rules = (await s.scalars(stmt)).all()
    done = failed = 0
    total = Decimal(0)
    for r in rules:
        existing = await s.scalar(select(SweepExecution.id).where(SweepExecution.rule_id == r.id, SweepExecution.business_date == d.isoformat()))
        if existing:
            continue
        try:
            async with s.begin_nested():
                ex = await run_rule(s, r, d)
            if ex:
                done += 1
                total += ex.amount
        except Exception:  # noqa: BLE001
            failed += 1
    return {"rules": len(rules), "executed": done, "failed": failed, "moved": str(total)}


async def validate_rule(s: AsyncSession, ctx, body: dict) -> tuple[Account, Account]:
    if body["type"] not in RULE_TYPES:
        raise AppError("VALIDATION_ERROR", "Unknown sweep type.")
    if body.get("direction", "to_master") not in DIRECTIONS:
        raise AppError("VALIDATION_ERROR", "Unknown sweep direction.")
    m, sub = await s.get(Account, body["master_account_id"]), await s.get(Account, body["sub_account_id"])
    for a in (m, sub):
        if a is None or a.company_id not in ctx.company_ids:
            raise AppError("NOT_FOUND", "Account not found.")
    if m.id == sub.id:
        raise AppError("VALIDATION_ERROR", "Master and sub-account must be different accounts.")
    if body["type"] in ("target", "loan", "investment") and body.get("target") in (None, ""):
        raise AppError("VALIDATION_ERROR", "Enter a target balance.")
    if body["type"] == "threshold" and body.get("threshold") in (None, ""):
        raise AppError("VALIDATION_ERROR", "Enter a threshold.")
    if body["type"] == "loan" and "credit" not in (sub.account_type, m.account_type):
        raise AppError("VALIDATION_ERROR", "A loan sweep needs a revolving loan account on one side.")
    for k in ("target", "threshold"):
        if body.get(k) not in (None, "") and Decimal(str(body[k])) < 0:
            raise AppError("VALIDATION_ERROR", f"{k.title()} cannot be negative.")
    # cycle check: a sub-account cannot already be the master of a chain that leads back
    seen, cur = {m.id}, sub.id
    for _ in range(10):
        parent = await s.scalar(select(SweepRule.master_account_id).where(SweepRule.sub_account_id == m.id, SweepRule.active.is_(True)))
        if parent is None:
            break
        if parent == sub.id:
            raise AppError("VALIDATION_ERROR", "That sweep would create a loop between the accounts.")
        m_id = parent
        seen.add(m_id)
        break
    _ = cur
    return m, sub


async def create_rule(s: AsyncSession, ctx, body: dict) -> SweepRule:
    m, sub = await validate_rule(s, ctx, body)
    st = await s.get(SweepStructure, body["structure_id"]) if body.get("structure_id") else None
    if st is None:
        st = await s.scalar(select(SweepStructure).where(SweepStructure.master_account_id == m.id))
    if st is None:
        st = SweepStructure(id=uuid7(), company_id=m.company_id, name=f"{m.nickname or m.account_number_last4} structure", master_account_id=m.id, structure_type=body["type"] if body["type"] != "threshold" else "target", active=True)
        s.add(st)
        await s.flush()
    r = SweepRule(id=uuid7(), company_id=m.company_id, structure_id=st.id, master_account_id=m.id, sub_account_id=sub.id, type=body["type"], target=Decimal(str(body["target"])) if body.get("target") not in (None, "") else None,
                  threshold=Decimal(str(body["threshold"])) if body.get("threshold") not in (None, "") else None, direction=body.get("direction", "to_master"), schedule=body.get("schedule", "daily"), active=True, created_by=ctx.user_id)
    s.add(r)
    await audit(s, ctx, "sweep.rule_created", "sweep_rule", r.id, after=body)
    return r


core_banking.register_eod("sweeps", run_all)
