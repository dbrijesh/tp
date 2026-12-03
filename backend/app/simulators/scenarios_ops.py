"""Control-panel scenarios for positive pay and ACH filters (SPEC 10, 10.1 #1)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import uuid7
from app.domain.pospay import service as pospay
from app.models.accounts import Account
from app.models.identity import Company
from app.models.ops import AchFilterRule, CheckIssue
from app.simulators import check_clearing, names
from app.simulators.control import register_scenario


async def _company_ids(s: AsyncSession, p: dict) -> list[str]:
    from app.core.deps import _hierarchy_ids

    co = await s.scalar(select(Company).where(Company.short_code == p.get("company", "northwind")))
    return await _hierarchy_ids(s, co.id)


async def present_checks(s: AsyncSession, p: dict) -> dict:
    return await check_clearing.daily_presentment(s, await _company_ids(s, p), int(p.get("accounts", 30)), bool(p.get("second", False)))


async def pospay_mismatch(s: AsyncSession, p: dict) -> dict:
    """Demo scenario 1: positive pay mismatch (altered amount)."""
    ids = await _company_ids(s, p)
    acct = (await s.scalars(select(Account).where(Account.company_id.in_(ids), Account.status == "open", Account.services_json.like('%"positive_pay"%'), Account.account_subtype.in_(("disbursement", "operating")))
                            .order_by(func.random()).limit(1))).first()
    n = str(910000 + int(uuid7()[-4:], 16) % 9000)
    issued = Decimal(p.get("amount", 4750))
    s.add(CheckIssue(id=uuid7(), company_id=acct.company_id, account_id=acct.id, check_number=n, amount=issued, issue_date=(clock.today() - timedelta(days=5)).isoformat(), payee_name="Apex Industrial Supply",
                     source="manual"))
    await s.flush()
    r = await pospay.present(s, acct, n, issued * 10 + Decimal("0.00"), "Apex Industrial Supply", "clearing", 1)
    exc = r.get("exception")
    return {"account": acct.nickname, "check_number": n, "issued": str(issued), "presented": str(issued * 10), "exception_id": exc.id if exc else None, "reasons": exc.reason_codes if exc else None}


async def ach_unauthorised(s: AsyncSession, p: dict) -> dict:
    ids = await _company_ids(s, p)
    acct = (await s.scalars(select(Account).where(Account.company_id.in_(ids), Account.status == "open", Account.services_json.like('%"ach_filter"%')).order_by(func.random()).limit(1))).first()
    exists = await s.scalar(select(AchFilterRule.id).where(AchFilterRule.account_id == acct.id))
    if not exists:
        s.add(AchFilterRule(id=uuid7(), company_id=acct.company_id, account_id=acct.id, mode="allow_listed", direction="debit", originator_company_id="6789012345", originator_name="PAYROLL PROCESSOR INC",
                            max_amount=Decimal(50000), sec_codes=["CCD", "CTX"]))
        await s.flush()
    o = names.ORIGINATORS[-1]
    return await pospay.ach_inbound(s, acct, o[0], o[1], "CCD", Decimal(p.get("amount", 8800)), "debit", o[2])


async def inbound_ach(s: AsyncSession, p: dict) -> dict:
    return await check_clearing.inbound_ach_run(s, await _company_ids(s, p), int(p.get("accounts", 15)))


async def cutoff_now(s: AsyncSession, p: dict) -> dict:
    """Apply the default decision to every open exception as if the cut-off just passed."""
    n = await pospay.apply_defaults(s, clock.now() + timedelta(days=1))
    return {"defaults_applied": n}


async def teller(s: AsyncSession, p: dict) -> dict:
    ids = await _company_ids(s, p)
    acct = (await s.scalars(select(Account).where(Account.company_id.in_(ids), Account.status == "open", Account.services_json.like('%"positive_pay"%')).order_by(func.random()).limit(1))).first()
    i = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.status == "outstanding", CheckIssue.void.is_(False), CheckIssue.stale.is_(False)).limit(1))).first()
    if i is None:
        raise AppError("NOT_FOUND", "No outstanding issue to encash on that account.")
    r = await pospay.present(s, acct, i.check_number, i.amount, i.payee_name, "teller", 1)
    return {"account": acct.nickname, "check": i.check_number, "result": r["result"]}


register_scenario("present_checks", "Positive pay", "Present checks now (clean items + exceptions)", present_checks)
register_scenario("pospay_mismatch", "Positive pay", "Positive pay mismatch: altered amount (fraud scenario 1)", pospay_mismatch)
register_scenario("ach_unauthorised", "Positive pay", "Unauthorised inbound ACH debit (ACH filter)", ach_unauthorised)
register_scenario("inbound_ach", "Positive pay", "Run inbound ACH debits", inbound_ach)
register_scenario("pospay_cutoff", "Positive pay", "Decision cut-off passes: apply default decisions", cutoff_now)
register_scenario("teller_presentment", "Positive pay", "Branch teller encashment (teller-line positive pay)", teller)
