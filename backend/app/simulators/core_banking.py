"""Core banking simulator (SPEC 10): ledger for Demo Bank accounts. Posts transactions, maintains ledger/available/collected/float balances,
holds and overdrafts, generates intraday activity, and closes the business day (EOD hooks)."""
from __future__ import annotations

import random
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import Float, func, select, type_coerce, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.models.accounts import Account, AccountBalance, BalanceSnapshot, Transaction
from app.simulators import names
from app.simulators.fx import rates

rng = random.Random()


class CoreBankingPort(Protocol):
    """Interface so a real core-banking adapter could replace the simulator."""

    async def post(self, s: AsyncSession, **kw: Any) -> Transaction: ...
    async def refresh(self, s: AsyncSession, account_ids: list[str]) -> list[str]: ...
    async def end_of_day(self, s: AsyncSession, business_date: date) -> dict: ...


EOD_HOOKS: list[tuple[str, Callable[[AsyncSession, date], Awaitable[Any]]]] = []


def register_eod(name: str, fn: Callable[[AsyncSession, date], Awaitable[Any]]) -> None:
    EOD_HOOKS.append((name, fn))


def signed(dc: str, amount: Decimal) -> Decimal:
    return amount if dc == "C" else -amount


def _ts(d: date, h: int | None = None) -> datetime:
    return datetime(d.year, d.month, d.day, h if h is not None else rng.randint(13, 21), rng.randint(0, 59), rng.randint(0, 59), tzinfo=UTC)


async def apply_to_balance(s: AsyncSession, acct: Account, dc: str, amount: Decimal, status: str, is_float: bool = False, float_days: int = 0) -> AccountBalance:
    bal = await s.get(AccountBalance, acct.id)
    if bal is None:
        bal = AccountBalance(account_id=acct.id, company_id=acct.company_id)
        s.add(bal)
    d = signed(dc, amount)
    if status in ("posted", "float"):
        bal.current_ledger += d
        bal.current_available += d
        if status == "float" and dc == "C":  # deposited item: ledger now, available later
            bal.current_available -= amount
            if float_days <= 1:
                bal.float_1day += amount
            else:
                bal.float_2plus += amount
            bal.total_float = bal.float_1day + bal.float_2plus
        else:
            bal.collected += d
    elif status == "memo":
        bal.current_available += d
    bal.base_current_ledger = rates.convert(bal.current_ledger, acct.currency, "USD")
    bal.base_current_available = rates.convert(bal.current_available, acct.currency, "USD")
    bal.as_of = utcnow()
    return bal


async def post(s: AsyncSession, *, account_id: str, dc: str, amount: Decimal, rail: str, bai_code: str, description: str, status: str = "posted",
               posted_date: date | None = None, notify: bool = True, **fields: Any) -> Transaction:
    """Post one transaction to the ledger and update balances. Used by payments, sweeps, simulators."""
    acct = await s.get(Account, account_id)
    today = posted_date or clock.today()
    group, _desc, _dc = R.BAI2_CODES.get(bai_code, ("miscellaneous", "", dc))
    t = Transaction(id=uuid7(), company_id=acct.company_id, account_id=account_id, posted_date=today.isoformat(), value_date=fields.pop("value_date", today.isoformat()),
                    report_date=today.isoformat(), posted_at=clock.now() if today == clock.today() else _ts(today), status=status, dc=dc, amount=amount,
                    currency=acct.currency, base_amount=rates.convert(amount, acct.currency, "USD"), bai_type_code=bai_code, bai_group=group,
                    rail=rail, description=description[:240], bank_ref=fields.pop("bank_ref", f"B{rng.randint(10**9, 10**10 - 1)}"), source_format="core",
                    created_at=utcnow(), **fields)
    s.add(t)
    if status in ("posted", "float", "memo"):
        bal = await apply_to_balance(s, acct, dc, amount, status, float_days=fields.get("float_days", 0) or 0)
        acct.last_activity_date = today.isoformat()
        if notify:
            await _notify(s, acct, t, bal)
    return t


async def _notify(s: AsyncSession, acct: Account, t: Transaction, bal: AccountBalance) -> None:
    bus.publish("transaction.posted", {"company_id": acct.company_id, "account_id": acct.id, "transaction_id": t.id, "amount": str(t.amount), "dc": t.dc,
                                       "currency": t.currency, "description": t.description, "rail": t.rail, "counterparty": t.counterparty_name,
                                       "base_amount": str(t.base_amount)})
    bus.publish("balance.updated", {"company_id": acct.company_id, "account_id": acct.id, "current_ledger": str(bal.current_ledger),
                                    "current_available": str(bal.current_available)})
    try:  # alert rules (ALRT-01): thresholds, overdraft, counterparty, BAI code
        from app.domain.alerts import service as alerts

        extra = {"account_id": acct.id, "amount": t.amount, "counterparty": t.counterparty_name, "bai_code": t.bai_type_code, "check_number": t.check_number}
        label = acct.nickname or f"••••{acct.account_number_last4}"
        code = "txn.credit_over" if t.dc == "C" else "txn.debit_over"
        await alerts.emit(s, code, acct.company_id, title=f"{'Credit' if t.dc == 'C' else 'Debit'} of {t.amount:,.2f} {t.currency} on {label}",
                          body=t.description, link=f"/transactions?id={t.id}", extra=extra, dedupe_key=f"txn:{t.id}")
        if t.counterparty_name:
            await alerts.emit(s, "txn.counterparty", acct.company_id, title=f"Transaction with {t.counterparty_name}: {t.amount:,.2f} {t.currency}",
                              extra=extra, dedupe_key=f"txncp:{t.id}")
        await alerts.emit(s, "txn.bai_code", acct.company_id, title=f"BAI {t.bai_type_code} on {label}", extra=extra, dedupe_key=f"txnbai:{t.id}")
        if t.check_number and t.rail == "check_paid":
            await alerts.emit(s, "txn.check_cleared", acct.company_id, title=f"Check {t.check_number} cleared for {t.amount:,.2f}", extra=extra,
                              dedupe_key=f"chk:{t.id}")
        if bal.current_available < -acct.overdraft_limit:
            await alerts.emit(s, "bal.overdraft", acct.company_id, title=f"{label} is overdrawn", body=f"Available balance is {bal.current_available:,.2f} {acct.currency}.",
                              link=f"/accounts/{acct.id}", extra={"account_id": acct.id}, dedupe_key=f"od:{acct.id}:{clock.today()}")
        subs = await alerts.balance_threshold_hits(s, acct, bal)
        _ = subs
    except Exception:  # noqa: BLE001  (alerting must never break the ledger)
        import logging

        logging.getLogger("etreasury.core").exception("alert evaluation failed")


async def refresh(s: AsyncSession, account_ids: list[str] | None = None, company_ids: list[str] | None = None, generate: bool = True) -> list[dict]:
    """ACCT-06 / DASH-07: on-demand refresh. The simulator may deliver a few new intraday items so the change is visible."""
    stmt = select(Account).where(Account.is_external.is_(False), Account.status == "open")
    if account_ids:
        stmt = stmt.where(Account.id.in_(account_ids))
    if company_ids:
        stmt = stmt.where(Account.company_id.in_(company_ids))
    accts = (await s.scalars(stmt.limit(2000))).all()
    out = []
    for a in accts:
        if generate and len(accts) <= 25 and rng.random() < 0.25:
            await generate_activity(s, a)
        a.last_refreshed_at = utcnow()
        bal = await s.get(AccountBalance, a.id)
        if bal:
            bal.as_of = utcnow()
            bal.source = "core"
        out.append({"account_id": a.id, "refreshed_at": a.last_refreshed_at.isoformat(), "source": "core"})
    return out


# ---- realistic intraday activity ---------------------------------------------------------------------------
HOT_SUBTYPES = ("operating", "payroll", "disbursement", "concentration_master", "commercial_checking", "lockbox_wholesale", "lockbox_retail", "deposit_only",
                "cda", "zba_master", "small_business_checking")


async def generate_activity(s: AsyncSession, acct: Account, kind: str | None = None, amount: Decimal | None = None) -> Transaction | None:
    st = acct.account_subtype
    kind = kind or rng.choice({"payroll": ["payroll", "ach_debit", "fee"], "lockbox_wholesale": ["lockbox"], "lockbox_retail": ["lockbox"],
                               "cda": ["check_paid"], "disbursement": ["check_paid", "ach_out", "wire_out"], "deposit_only": ["deposit"]}.get(
        st, ["ach_in", "ach_debit", "wire_in", "wire_out", "check_paid", "card", "fee", "deposit", "rtp_in"]))
    amt = amount or Decimal(str(round(rng.choice([rng.uniform(200, 5000), rng.uniform(5000, 60000), rng.uniform(60000, 400000)]), 2)))
    cust, vend = rng.choice(names.CUSTOMERS), rng.choice(names.VENDORS)
    e2e = f"E2E{rng.randint(10**9, 10**10 - 1)}"
    if kind == "ach_in":
        return await post(s, account_id=acct.id, dc="C", amount=amt, rail="ach", bai_code="142", description=f"ACH CREDIT {cust} {rng.choice(names.MEMOS)}",
                          counterparty_name=cust, sec_code="CCD", rail_subtype="CCD", ach_company_name=cust[:16].upper(), ach_company_id=f"1{rng.randint(10**8, 10**9 - 1)}",
                          ach_entry_desc="INV PYMT", trace_number=f"02100002{rng.randint(10**6, 10**7 - 1)}", category="Customer receipt")
    if kind == "ach_debit":
        o = rng.choice(names.ORIGINATORS)
        return await post(s, account_id=acct.id, dc="D", amount=min(amt, Decimal("25000")), rail="ach", bai_code="451", description=f"ACH DEBIT {o[0]} {o[2]}",
                          counterparty_name=o[0].title(), sec_code="CCD", rail_subtype="CCD", ach_company_name=o[0], ach_company_id=o[1], ach_entry_desc=o[2],
                          trace_number=f"02100002{rng.randint(10**6, 10**7 - 1)}", category="Vendor payment")
    if kind == "payroll":
        return await post(s, account_id=acct.id, dc="D", amount=amt * 3, rail="ach", bai_code="469", description="ACH PAYROLL BATCH PPD", counterparty_name="Payroll batch",
                          sec_code="PPD", rail_subtype="PPD", ach_company_name="NORTHWIND PAYROLL", ach_company_id="1550000001", ach_entry_desc="PAYROLL",
                          batch_number=f"{rng.randint(1, 999):03d}", category="Payroll")
    if kind == "wire_in":
        return await post(s, account_id=acct.id, dc="C", amount=amt * 4, rail="wire", bai_code="195", description=f"INCOMING WIRE {cust}", counterparty_name=cust,
                          rail_subtype="customer", imad=f"{clock.today():%Y%m%d}MMQFMP{rng.randint(10**5, 10**6 - 1)}", omad=f"{clock.today():%Y%m%d}B1QDRC{rng.randint(10**5, 10**6 - 1)}",
                          category="Customer receipt")
    if kind == "wire_out":
        return await post(s, account_id=acct.id, dc="D", amount=amt * 2, rail="wire", bai_code="495", description=f"OUTGOING WIRE {vend}", counterparty_name=vend,
                          rail_subtype="customer", imad=f"{clock.today():%Y%m%d}MMQFMP{rng.randint(10**5, 10**6 - 1)}", category="Vendor payment")
    if kind == "rtp_in":
        return await post(s, account_id=acct.id, dc="C", amount=min(amt, Decimal("90000")), rail="rtp", bai_code="195", description=f"RTP CREDIT {cust}", counterparty_name=cust,
                          rail_subtype="credit_transfer", end_to_end_id=e2e, category="Customer receipt")
    if kind == "check_paid":
        num = str(rng.randint(10000, 99999))
        return await post(s, account_id=acct.id, dc="D", amount=amt, rail="check_paid", bai_code="475", description=f"CHECK PAID #{num}", counterparty_name=vend,
                          check_number=num, check_paid_date=clock.today().isoformat(), image_front_key=f"chk-{uuid7()[:8]}", image_back_key=f"chkb-{uuid7()[:8]}",
                          pp_status="matched", category="Vendor payment")
    if kind == "lockbox":
        return await post(s, account_id=acct.id, dc="C", amount=amt, rail="lockbox", bai_code="115", description=f"LOCKBOX DEPOSIT {cust}", counterparty_name=cust,
                          lockbox_number=f"LB{rng.randint(1000, 9999)}", deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}", category="Customer receipt",
                          check_number=str(rng.randint(1000, 9999)), remittance_text=f"INV {rng.randint(10000, 99999)}")
    if kind == "deposit":
        return await post(s, account_id=acct.id, dc="C", amount=amt, rail="check_deposit", bai_code="174", description="DEPOSIT", category="Customer receipt",
                          status="float", float_days=1, deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}")
    if kind == "card":
        return await post(s, account_id=acct.id, dc="C", amount=min(amt, Decimal("8000")), rail="card", bai_code="266", description="CARD SETTLEMENT", counterparty_name="Merchant services",
                          category="Card settlement")
    if kind == "fee":
        return await post(s, account_id=acct.id, dc="D", amount=Decimal(str(round(rng.uniform(5, 150), 2))), rail="fee", bai_code=rng.choice(["661", "666", "672", "673"]),
                          description="ANALYSIS / SERVICE FEE", category="Bank fee")
    if kind == "ach_out":
        return await post(s, account_id=acct.id, dc="D", amount=amt, rail="ach", bai_code="469", description=f"ACH CREDIT ORIGINATED {vend}", counterparty_name=vend, sec_code="CCD",
                          rail_subtype="CCD", ach_entry_desc="VENDOR", category="Vendor payment")
    return None


async def tick(s: AsyncSession, n: int | None = None) -> int:
    """Scheduled intraday activity (dev): a handful of postings across active accounts."""
    n = n or rng.randint(2, 6)
    ids = (await s.scalars(select(Account.id).where(Account.is_external.is_(False), Account.status == "open",
                                                    Account.account_subtype.in_(HOT_SUBTYPES)).order_by(func.random()).limit(n))).all()
    cnt = 0
    for aid in ids:
        a = await s.get(Account, aid)
        if await generate_activity(s, a):
            cnt += 1
    return cnt


# ---- end of day --------------------------------------------------------------------------------------------
async def end_of_day(s: AsyncSession, business_date: date | None = None) -> dict:
    """Close the business day: roll balances, snapshots, averages, float roll, pending->posted, interest, then module hooks (sweeps, etc)."""
    d = business_date or clock.today()
    iso = d.isoformat()
    month_start = d.replace(day=1).isoformat()
    year_start = date(d.year, 1, 1).isoformat()
    # promote pending items due today or earlier
    pend = (await s.scalars(select(Transaction).where(Transaction.status == "pending", Transaction.expected_post_date <= iso))).all()
    for t in pend:
        t.status = "posted"
        t.posted_date = iso
        a = await s.get(Account, t.account_id)
        await apply_to_balance(s, a, t.dc, t.amount, "posted")
    bals = (await s.scalars(select(AccountBalance))).all()
    n = 0
    for b in bals:
        # float rolls forward: 1-day becomes available, 2+ becomes 1-day
        b.current_available += b.float_1day
        b.float_1day, b.float_2plus = b.float_2plus, Decimal(0)
        b.total_float = b.float_1day + b.float_2plus
        b.collected = b.current_ledger - b.total_float
        b.closing_ledger = b.current_ledger
        b.closing_available = b.current_available
        b.opening_ledger = b.current_ledger
        b.opening_available = b.current_available
        b.cda_first_presentment = b.cda_second_presentment = b.cda_total_presentment = b.cda_funding_requirement = Decimal(0)
        b.prior_day_date = iso
        for code, amt in (("015", b.closing_ledger), ("045", b.closing_available)):
            existing = await s.get(BalanceSnapshot, (b.account_id, iso, code))
            if existing:
                existing.amount = amt
            else:
                s.add(BalanceSnapshot(account_id=b.account_id, as_of=iso, balance_type_code=code, amount=amt, source="core"))
        n += 1
    await s.flush()
    # averages from snapshots (single grouped queries)
    for col, since in (("avg_ledger_mtd", month_start), ("avg_ledger_ytd", year_start)):
        rows = (await s.execute(select(BalanceSnapshot.account_id, func.avg(type_coerce(BalanceSnapshot.amount, Float))).where(
            BalanceSnapshot.balance_type_code == "015", BalanceSnapshot.as_of >= since, BalanceSnapshot.as_of <= iso).group_by(BalanceSnapshot.account_id))).all()
        for aid, avg in rows:  # AVG over the integer minor-unit column comes back in minor units
            await s.execute(update(AccountBalance).where(AccountBalance.account_id == aid).values({col: Decimal(str(avg)) / Decimal(10000)}))
    results: dict[str, Any] = {"business_date": iso, "accounts_rolled": n, "pending_promoted": len(pend)}
    for name, hook in EOD_HOOKS:
        try:
            results[name] = await hook(s, d)
        except Exception as e:  # noqa: BLE001
            import logging

            logging.getLogger("etreasury.eod").exception("EOD hook %s failed", name)
            results[name] = f"failed: {e}"
    bus.publish("balance.updated", {"company_id": None, "event": "eod", "business_date": iso})
    return results


async def advance_one_business_day(s: AsyncSession) -> dict:
    """Presenter tool: run EOD for today, then move the clock to the next business day morning."""
    res = await end_of_day(s, clock.today())
    nxt = calendars.next_business_day("USD-FED", clock.today())
    target = datetime.combine(nxt, datetime.min.time(), tzinfo=clock.tz).replace(hour=7, minute=30)
    delta = target.astimezone(UTC) - clock.now()
    clock.advance(seconds=delta.total_seconds())
    res["new_business_date"] = clock.today().isoformat()
    return res


_ = timedelta
