"""Check clearing simulator (SPEC 10): daily presented items against issues with a mix of clean matches and exceptions
(amount altered, payee altered, no issue, duplicate, stale, void); CDA first/second presentment; teller presentments; inbound ACH debits."""
from __future__ import annotations

import random
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.domain.pospay import service as pospay
from app.models.accounts import Account
from app.models.ops import CheckIssue
from app.simulators import names

rng = random.Random(4242)
EXCEPTION_KINDS = ["amount_altered", "payee_altered", "no_issue", "duplicate", "stale", "void"]


async def _accounts(s: AsyncSession, company_ids: list[str] | None, service: str = "positive_pay", limit: int = 40) -> list[Account]:
    stmt = select(Account).where(Account.status == "open", Account.is_external.is_(False), Account.services_json.like(f'%"{service}"%'))
    if company_ids:
        stmt = stmt.where(Account.company_id.in_(company_ids))
    return list((await s.scalars(stmt.order_by(func.random()).limit(limit))).all())


async def present_for(s: AsyncSession, acct: Account, clean: int = 4, exceptions: list[str] | None = None, second: bool = False) -> dict:
    """Present clean matches for outstanding issues, then one exception of each requested kind."""
    out = {"paid": 0, "exceptions": 0, "stop_hits": 0}
    pres = 2 if (acct.cda_flag and second) else 1
    issues = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.status == "outstanding", CheckIssue.void.is_(False), CheckIssue.stale.is_(False))
                              .order_by(func.random()).limit(clean))).all()
    for i in issues:
        r = await pospay.present(s, acct, i.check_number, i.amount, i.payee_name, "clearing", pres)
        out["paid" if r["result"] == "paid" else "exceptions" if r["result"] == "exception" else "stop_hits"] += 1
    for kind in exceptions or []:
        r = await _exception(s, acct, kind, pres)
        if r:
            out["exceptions"] += 1
    return out


async def _exception(s: AsyncSession, acct: Account, kind: str, presentment: int = 1) -> dict | None:
    base = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id).order_by(func.random()).limit(1))).first()
    if kind == "no_issue":
        n = str(rng.randint(900000, 999999))
        return await pospay.present(s, acct, n, Decimal(rng.randint(200, 9000)), rng.choice(names.VENDORS), "clearing", presentment)
    if base is None:
        return None
    if kind == "amount_altered":
        i = await _fresh_issue(s, acct, base)
        return await pospay.present(s, acct, i.check_number, i.amount + Decimal(rng.choice([1000, 2500, 9000])), i.payee_name, "clearing", presentment)
    if kind == "payee_altered":
        i = await _fresh_issue(s, acct, base)
        return await pospay.present(s, acct, i.check_number, i.amount, rng.choice(names.VENDORS) + " Holdings", "clearing", presentment, force_exception=["PAYEE_MISMATCH"])
    if kind == "duplicate":
        paid = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.status == "paid").order_by(func.random()).limit(1))).first()
        if paid:
            return await pospay.present(s, acct, paid.check_number, paid.amount, paid.payee_name, "clearing", presentment)
        return None
    if kind == "stale":
        stale = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.stale.is_(True)).limit(1))).first()
        if stale:
            return await pospay.present(s, acct, stale.check_number, stale.amount, stale.payee_name, "clearing", presentment)
        return None
    if kind == "void":
        v = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.void.is_(True)).limit(1))).first()
        if v:
            return await pospay.present(s, acct, v.check_number, v.amount, v.payee_name, "clearing", presentment)
    return None


async def _fresh_issue(s: AsyncSession, acct: Account, fallback: CheckIssue) -> CheckIssue:
    i = (await s.scalars(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.status == "outstanding", CheckIssue.void.is_(False), CheckIssue.stale.is_(False))
                         .order_by(func.random()).limit(1))).first()
    return i or fallback


async def daily_presentment(s: AsyncSession, company_ids: list[str] | None = None, accounts: int = 30, second: bool = False) -> dict:
    """The morning presentment run: every enrolled account gets clean items and, for some, a mix of exceptions."""
    tot = {"accounts": 0, "paid": 0, "exceptions": 0, "stop_hits": 0}
    for a in await _accounts(s, company_ids, "positive_pay", accounts):
        exc = rng.sample(EXCEPTION_KINDS, k=rng.choice([0, 0, 1, 1, 2]))
        r = await present_for(s, a, rng.randint(1, 5), exc, second)
        tot["accounts"] += 1
        for k in ("paid", "exceptions", "stop_hits"):
            tot[k] += r[k]
    for a in await _accounts(s, company_ids, "reverse_positive_pay", 10):  # reverse positive pay: everything is listed for review
        r = await present_for(s, a, rng.randint(2, 4), [], second)
        tot["exceptions"] += r["exceptions"] + r["paid"]
    return tot


async def inbound_ach_run(s: AsyncSession, company_ids: list[str] | None = None, accounts: int = 15) -> dict:
    """Inbound ACH debits from a set of originators, some unauthorised (for ACH filter demos)."""
    tot = {"posted": 0, "exception": 0, "returned": 0}
    for a in await _accounts(s, company_ids, "ach_filter", accounts):
        o = rng.choice(names.ORIGINATORS)
        r = await pospay.ach_inbound(s, a, o[0], o[1], rng.choice(["CCD", "CCD", "PPD", "CTX"]), Decimal(rng.randint(200, 40000)), "debit", o[2])
        tot[{"posted": "posted", "exception": "exception", "returned": "returned"}[r["result"]]] += 1
    return tot
