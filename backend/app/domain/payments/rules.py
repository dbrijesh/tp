"""Payment business rules: type tree, effective dates, fees, FX quotes/deals, duplicates, beneficiary snapshot (PAY-01, 15, 17, 18; XFER-09)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core import security
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.identity import Company
from app.models.payments import FeeSchedule, FxDeal, FxQuote, Payment, PayeeAccount, Payee
from app.simulators.fx import QUOTE_TTL, rates

NETWORK_LIMITS = {"RTP": Decimal(1_000_000), "FedNow": Decimal(500_000)}
PURPOSE_REQUIRED = {"IN", "AE", "CN", "BR", "MX"}
HIGH_RISK = {"KP", "IR", "SY", "CU"}


def tree_node(rail: str, ptype: str, subtype: str | None) -> dict:
    for n in R.PAYMENT_TREE:
        if n["rail"] == rail and n["payment_type"] == ptype and (subtype is None or n["payment_subtype"] == subtype):
            if n.get("view_only"):
                raise AppError("UNSUPPORTED", "Drawdown requests are view-only in this prototype.")
            return n
    raise AppError("VALIDATION_ERROR", f"'{rail} / {ptype} / {subtype}' is not an available payment type.")


def rail_key(p_or_rail: Any, same_day: bool = False) -> str:
    rail = p_or_rail if isinstance(p_or_rail, str) else p_or_rail.rail
    sd = same_day if isinstance(p_or_rail, str) else p_or_rail.same_day_ach
    if rail in ("ach_credit", "ach_debit"):
        return "ach_same_day" if sd else "ach"
    return rail


def base_amount(amount: Decimal, currency: str) -> Decimal:
    return rates.convert(amount, currency, "USD")


def quantize(amount: Decimal, currency: str) -> Decimal:
    minor = R.CURRENCY_MINOR.get(currency, 2)
    return amount.quantize(Decimal(1).scaleb(-minor), rounding=ROUND_HALF_UP)


def earliest_effective(rail: str, same_day: bool, currency: str = "USD", now: datetime | None = None) -> dict:
    """Earliest sensible value date and why (XFER-09, PAY-12). ACH standard settles next business day; same-day and wires go today before the cut-off."""
    now = now or clock.now()
    key = rail_key(rail, same_day)
    today = now.astimezone(clock.tz).date()
    cal = calendars.calendar_for(rail if rail != "ach_credit" and rail != "ach_debit" else "ach", currency)
    if rail == "instant":
        return {"date": today.isoformat(), "reason": None, "cutoff": calendars.cutoff_status("instant", now)}
    st = calendars.cutoff_status(key if key != "ach_same_day" else "ach_same_day", now, "fx" if (rail == "wire_intl" and currency != "USD") else "*", currency)
    if key == "ach":  # standard ACH: effective entry date is at least the next business day
        d = calendars.next_business_day(cal, today)
        return {"date": d.isoformat(), "reason": "Standard ACH settles on the next business day.", "cutoff": st}
    if st["open"]:
        return {"date": today.isoformat(), "reason": None, "cutoff": st}
    d = calendars.next_business_day(cal, today) if st["business_day"] else calendars.roll_forward(cal, today)
    why = "The cut-off for today has passed." if st["business_day"] else "Today is not a business day for this payment type."
    return {"date": d.isoformat(), "reason": f"{why} The earliest date is {d.strftime('%a %d %b')}.", "cutoff": st}


async def fee_for(s: AsyncSession, ctx: Ctx, rail: str, subtype: str | None, same_day: bool, fx: bool) -> dict:
    company = await s.get(Company, ctx.company_id)
    tier = company.tier if company else "standard"
    prod = "*"
    key = {"ach_credit": "ach_credit", "ach_debit": "ach_debit"}.get(rail, rail)
    if rail in ("ach_credit", "ach_debit") and same_day:
        prod = "same_day"
    elif rail == "wire_intl" and fx:
        prod = "fx"
    elif rail == "check" and subtype == "official_check":
        prod = "official_check"
    rows = (await s.scalars(select(FeeSchedule).where(FeeSchedule.tier == tier, FeeSchedule.rail == key))).all()
    row = next((r for r in rows if r.product == prod), None) or next((r for r in rows if r.product == "*"), None)
    if row is None:
        return {"amount": "0", "currency": "USD", "description": "No fee"}
    return {"amount": format(row.fee, "f"), "currency": row.currency, "description": row.description, "tier": tier}


# ---- FX quotes and deals (6.6, PAY-15) --------------------------------------------------------------------------------------
async def create_quote(s: AsyncSession, ctx: Ctx, buy: str, sell: str, amount: Decimal, side: str = "buy", tenor: str = "SPOT") -> FxQuote:
    if buy == sell:
        raise AppError("VALIDATION_ERROR", "Choose two different currencies.")
    company = await s.get(Company, ctx.company_id)
    rate, mid, bps = rates.firm_rate(sell, buy, company.tier if company else "standard", tenor)  # units of `buy` per 1 `sell`
    if side == "buy":
        buy_amt, sell_amt = amount, (amount / rate)
    else:
        sell_amt, buy_amt = amount, (amount * rate)
    sell_amt, buy_amt = quantize(sell_amt, sell), quantize(buy_amt, buy)
    spot = calendars.next_business_day("USD-FED", clock.today(), 2)
    months = {"SPOT": 0, "1W": 0, "1M": 1, "3M": 3, "6M": 6, "12M": 12}.get(tenor, 0)
    vd = spot if tenor == "SPOT" else spot + timedelta(days=30 * months if months else 7)
    q = FxQuote(id=uuid7(), company_id=ctx.company_id, pair=f"{buy}/{sell}", side=side, buy_currency=buy, sell_currency=sell, amount=amount, rate=rate, mid_rate=mid, spread_bps=Decimal(bps),
                converted_amount=sell_amt if side == "buy" else buy_amt, tenor=tenor, value_date=vd.isoformat(), expires_at=utcnow() + QUOTE_TTL)
    q.__dict__["_buy_amt"], q.__dict__["_sell_amt"] = buy_amt, sell_amt
    s.add(q)
    return q


def quote_dict(q: FxQuote) -> dict:
    buy_amt = q.__dict__.get("_buy_amt") or (q.amount if q.side == "buy" else q.converted_amount)
    sell_amt = q.__dict__.get("_sell_amt") or (q.converted_amount if q.side == "buy" else q.amount)
    return {"id": q.id, "pair": q.pair, "buy_currency": q.buy_currency, "sell_currency": q.sell_currency, "buy_amount": format(buy_amt, "f"), "sell_amount": format(sell_amt, "f"),
            "rate": format(q.rate, "f"), "mid_rate": format(q.mid_rate, "f"), "spread_bps": str(q.spread_bps), "tenor": q.tenor, "value_date": q.value_date, "expires_at": q.expires_at.isoformat(),
            "seconds_left": max(0, int((q.expires_at - utcnow()).total_seconds())), "side": q.side}


async def book_deal(s: AsyncSession, ctx: Ctx, quote_id: str) -> FxDeal:
    q = await s.get(FxQuote, quote_id)
    if q is None or q.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Quote not found.")
    if q.used:
        raise AppError("CONFLICT", "This quote was already booked.")
    if q.expires_at < utcnow():
        raise AppError("VALIDATION_ERROR", "The quote expired (quotes last 30 seconds). Request a new one.")
    n = len((await s.scalars(select(FxDeal.id).where(FxDeal.company_id == q.company_id))).all())
    buy_amt = q.amount if q.side == "buy" else quantize(q.amount * q.rate, q.buy_currency)
    sell_amt = quantize(q.amount / q.rate, q.sell_currency) if q.side == "buy" else q.amount
    d = FxDeal(id=uuid7(), company_id=q.company_id, deal_reference=f"FX-{clock.today().year}-{n + 1:05d}", quote_id=q.id, pair=q.pair, buy_currency=q.buy_currency, sell_currency=q.sell_currency,
               buy_amount=buy_amt, sell_amount=sell_amt, rate=q.rate, tenor=q.tenor, trade_date=clock.today().isoformat(), value_date=q.value_date or clock.today().isoformat(), status="open",
               created_by=ctx.user_id)
    q.used = True
    s.add(d)
    return d


async def resolve_fx(s: AsyncSession, ctx: Ctx, pay_ccy: str, debit_ccy: str, amount: Decimal, quote_id: str | None, deal_id: str | None, lock: bool = False) -> dict:
    """Debit amount for a payment in another currency. `lock=True` (submit) books a firm deal; at draft time it is an indicative/quoted figure."""
    if pay_ccy == debit_ccy:
        return {"fx": False, "debit_amount": amount, "debit_currency": debit_ccy, "rate": None, "deal_id": None}
    if deal_id:
        d = await s.get(FxDeal, deal_id)
        if d is None or d.company_id not in ctx.company_ids or d.status != "open" or d.buy_currency != pay_ccy or d.sell_currency != debit_ccy:
            raise AppError("VALIDATION_ERROR", "That FX deal cannot be used for this payment (currency pair or status).")
        if d.buy_amount - d.utilised_amount < amount:
            raise AppError("VALIDATION_ERROR", f"The FX deal has only {d.buy_amount - d.utilised_amount:,.2f} {pay_ccy} left.")
        return {"fx": True, "debit_amount": quantize(amount / d.rate, debit_ccy), "debit_currency": debit_ccy, "rate": d.rate, "deal_id": d.id}
    if quote_id:
        q = await s.get(FxQuote, quote_id)
        if q is None or q.company_id not in ctx.company_ids or q.buy_currency != pay_ccy or q.sell_currency != debit_ccy:
            raise AppError("VALIDATION_ERROR", "That FX quote does not match this payment.")
        if q.expires_at < utcnow() and lock:
            raise AppError("VALIDATION_ERROR", "The FX quote expired (quotes last 30 seconds). Get a new quote to continue.")
        if lock and not q.used:
            deal = await book_deal(s, ctx, q.id)
            return {"fx": True, "debit_amount": quantize(amount / deal.rate, debit_ccy), "debit_currency": debit_ccy, "rate": deal.rate, "deal_id": deal.id}
        return {"fx": True, "debit_amount": quantize(amount / q.rate, debit_ccy), "debit_currency": debit_ccy, "rate": q.rate, "deal_id": None}
    company = await s.get(Company, ctx.company_id)
    rate, _mid, _bps = rates.firm_rate(debit_ccy, pay_ccy, company.tier if company else "standard")
    if lock:  # submit with no quote: book a firm spot deal at the current rate
        q = await create_quote(s, ctx, pay_ccy, debit_ccy, amount, "buy")
        await s.flush()
        deal = await book_deal(s, ctx, q.id)
        return {"fx": True, "debit_amount": quantize(amount / deal.rate, debit_ccy), "debit_currency": debit_ccy, "rate": deal.rate, "deal_id": deal.id}
    return {"fx": True, "debit_amount": quantize(amount / rate, debit_ccy), "debit_currency": debit_ccy, "rate": rate, "deal_id": None}


# ---- duplicates (PAY-17) -----------------------------------------------------------------------------------------------------
async def find_duplicates(s: AsyncSession, ctx: Ctx, payee_id: str | None, payee_name: str | None, amount: Decimal, currency: str, value_date: str, exclude_id: str | None = None) -> list[Payment]:
    d = date.fromisoformat(value_date)
    stmt = select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.amount == amount, Payment.currency == currency, Payment.value_date >= (d - timedelta(days=3)).isoformat(),
                                 Payment.value_date <= (d + timedelta(days=3)).isoformat(),
                                 Payment.status.notin_(("DRAFT", "DELETED", "CANCELLED", "REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "FORMAT_REJECTED", "EXPIRED", "RETURNED", "REVERSED")))
    stmt = stmt.where(Payment.payee_id == payee_id) if payee_id else stmt.where(Payment.payee_name == payee_name)
    if exclude_id:
        stmt = stmt.where(Payment.id != exclude_id)
    return list((await s.scalars(stmt.limit(5))).all())


# ---- beneficiary snapshot --------------------------------------------------------------------------------------------------------
async def beneficiary_snapshot(s: AsyncSession, payee: Payee | None, acct: PayeeAccount | None, one_time: dict | None) -> dict:
    """The details actually used to build messages. Stored on the payment so repairs and later payee edits do not change a payment in flight."""
    if payee and acct:
        return {"name": payee.name, "type": payee.type, "address": payee.address_json or {}, "country": payee.country, "email": payee.email, "account_number_enc": acct.account_number_enc,
                "last4": acct.last4, "routing_number": acct.routing_number, "bic": acct.bic, "iban": acct.iban, "local_clearing_code": acct.local_clearing_code,
                "bank_name": acct.bank_name, "bank_country": acct.bank_country, "intermediary_bic": acct.intermediary_bic, "account_type": acct.account_type}
    ot = dict(one_time or {})
    num = (ot.get("account_number") or ot.get("iban") or "").replace(" ", "")
    return {"name": ot.get("name"), "type": ot.get("type", "business"), "address": ot.get("address") or {}, "country": (ot.get("country") or ot.get("bank_country") or "US").upper(),
            "email": ot.get("email"), "account_number_enc": security.encrypt(ot["account_number"]) if ot.get("account_number") else None, "last4": num[-4:],
            "routing_number": ot.get("routing_number"), "bic": (ot.get("bic") or None) and ot["bic"].upper(),
            "iban": (ot.get("iban") or None) and ot["iban"].replace(" ", "").upper(), "local_clearing_code": ot.get("local_clearing_code"), "bank_name": ot.get("bank_name"),
            "bank_country": (ot.get("bank_country") or "US").upper(), "intermediary_bic": ot.get("intermediary_bic"), "account_type": ot.get("account_type", "checking")}


def snap_number(b: dict) -> str:
    """Decrypt the account number held (encrypted at rest) in a beneficiary snapshot."""
    if b.get("account_number_enc"):
        return security.decrypt(b["account_number_enc"])
    return b.get("iban") or ""


def mask_snapshot(b: dict | None) -> dict | None:
    if not b:
        return None
    out = {k: v for k, v in b.items() if k not in ("account_number", "account_number_enc")}
    out["number_masked"] = f"••••{b.get('last4', '')}"
    if out.get("iban"):
        out["iban"] = f"{out['iban'][:4]}••••{out['iban'][-4:]}"
    return out
