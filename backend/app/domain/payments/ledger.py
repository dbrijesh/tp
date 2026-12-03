"""Ledger postings for payments via the core banking simulator: debits, credits, fees, returns, reversals (XFER-08, PAY-18)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.models.accounts import Account, Transaction
from app.models.payments import Payment
from app.simulators import core_banking

ORIGIN = {"single": "portal", "template": "template", "template_group": "template", "batch": "portal", "import": "import", "recurring": "recurring", "api": "api", "ai_draft": "portal"}
FEE_BAI = {"wire_domestic": "672", "wire_intl": "672", "instant": "673", "ach_credit": "673", "ach_debit": "673", "check": "666", "book": "666"}


def _common(p: Payment) -> dict:
    return dict(related_payment_id=p.id, originated_in_portal=True, initiated_by=p.created_by, template_id=p.template_id, recurring_series_id=p.recurring_series_id,
                origination_channel=ORIGIN.get(p.entry_mode, "portal"), customer_ref=p.customer_reference or p.reference, end_to_end_id=p.e2e_id or p.reference, counterparty_name=p.payee_name,
                remittance_text=p.remittance_text, value_date=(p.effective_date or p.value_date), category={"payroll": "Payroll", "tax": "Tax", "child_support": "Benefits"}.get(p.payment_type, "Vendor payment"))


async def post_debit(s: AsyncSession, p: Payment, debit: Account) -> Transaction | None:
    """Money leaves the client's account (wires/instant/book at release, ACH credits at settlement)."""
    amt = p.debit_amount or p.amount
    base = _common(p)
    if p.rail == "book":
        if p.payment_type == "loan" and p.payment_subtype == "drawdown":
            return None  # drawdown credits the deposit account only (see post_credit)
        bai = "555" if p.payment_type == "loan" else "501"
        if p.payment_subtype == "payment_principal":
            bai = "561"
        elif p.payment_subtype == "payment_interest":
            bai = "557"
        rail = {"loan": "loan", "card": "card"}.get(p.payment_type, "internal" if p.payment_type == "internal_transfer" else "book")
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail=rail, bai_code=bai, description=f"TRANSFER {p.reference} {p.payee_name or ''}".strip(), **base)
    if p.rail == "ach_credit":
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail="ach", bai_code="469", description=f"ACH {p.payment_type.upper()} {p.payee_name or ''}", sec_code=(p.sec_code or "CCD").replace("+", ""),
                                       rail_subtype=p.sec_code, addenda_type=p.addenda_type, trace_number=p.trace_number, same_day=p.same_day_ach, ach_entry_desc=p.ach_entry_desc, batch_number=p.ach_batch_number,
                                       **base)
    if p.rail == "wire_domestic":
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail="wire", bai_code="495", description=f"WIRE OUT {p.payee_name or ''}", rail_subtype="customer", imad=p.imad, omad=p.omad, **base)
    if p.rail == "wire_intl":
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail="intl_wire", bai_code="491", description=f"INTL WIRE {p.payee_name or ''} {p.currency}", rail_subtype="customer",
                                       uetr=p.uetr, **base)
    if p.rail == "instant":
        net = "fednow" if p.payment_type == "fednow" else "rtp"
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail=net, bai_code="495", description=f"{net.upper()} {p.payee_name or ''}", rail_subtype=p.payment_subtype, **base)
    return None


async def post_credit(s: AsyncSession, p: Payment, credit: Account | None = None, account_id: str | None = None) -> Transaction | None:
    """Internal credit leg (book/internal transfers, loan drawdown) or inbound credit for ACH collections."""
    acct = credit or (await s.get(Account, account_id or p.credit_account_id) if (account_id or p.credit_account_id) else None)
    base = _common(p)
    if p.rail == "book" and acct is not None:
        if p.payment_type == "loan" and p.payment_subtype != "drawdown":
            return await core_banking.post(s, account_id=acct.id, dc="C", amount=p.amount, rail="loan", bai_code="561" if p.payment_subtype == "payment_principal" else "557" if p.payment_subtype == "payment_interest" else "555",
                                           description=f"LOAN PAYMENT {p.reference}", **base)
        bai = "171" if p.payment_type == "loan" else "201"
        rail = "loan" if p.payment_type == "loan" else "internal" if p.payment_type == "internal_transfer" else "book"
        return await core_banking.post(s, account_id=acct.id, dc="C", amount=p.amount, rail=rail, bai_code=bai, description=f"TRANSFER {p.reference} FROM {p.payee_name or 'account'}", **base)
    if p.rail == "ach_debit" and p.debit_account_id:  # collections: money comes IN to the originator's account
        a = await s.get(Account, p.debit_account_id)
        return await core_banking.post(s, account_id=a.id, dc="C", amount=p.amount, rail="ach", bai_code="142", description=f"ACH COLLECTION {p.payee_name or ''}", sec_code=(p.sec_code or "CCD").replace("+", ""),
                                       rail_subtype=p.sec_code, trace_number=p.trace_number, **base)
    return None


async def post_fee(s: AsyncSession, p: Payment, debit: Account) -> Transaction | None:
    fee = p.fee_amount
    if not fee or fee <= 0:
        return None
    return await core_banking.post(s, account_id=debit.id, dc="D", amount=fee, rail="fee", bai_code=FEE_BAI.get(p.rail, "666"), description=f"FEE {p.reference} {p.rail.replace('_', ' ').upper()}",
                                   related_payment_id=p.id, category="Bank fee", customer_ref=p.reference, originated_in_portal=True, initiated_by=p.created_by)


async def post_return(s: AsyncSession, p: Payment, code: str, debit: Account) -> Transaction | None:
    """Returned ACH credit / returned wire: funds come back to the debit account."""
    amt = p.debit_amount or p.amount
    if p.rail == "ach_credit":
        return await core_banking.post(s, account_id=debit.id, dc="C", amount=amt, rail="return", bai_code="146", description=f"ACH RETURN {code} {p.payee_name or ''}", rail_subtype=code, sec_code=(p.sec_code or "CCD").replace("+", ""),
                                       related_payment_id=p.id, trace_number=p.trace_number, counterparty_name=p.payee_name, category="Vendor payment")
    if p.rail == "ach_debit":
        return await core_banking.post(s, account_id=debit.id, dc="D", amount=amt, rail="return", bai_code="456", description=f"ACH RETURN {code} {p.payee_name or ''}", rail_subtype=code,
                                       related_payment_id=p.id, trace_number=p.trace_number, counterparty_name=p.payee_name)
    return await core_banking.post(s, account_id=debit.id, dc="C", amount=amt, rail="return", bai_code="196", description=f"WIRE RETURN {p.payee_name or ''}", rail_subtype="return", related_payment_id=p.id,
                                   counterparty_name=p.payee_name)


async def post_reversal(s: AsyncSession, p: Payment, debit: Account, reason: str) -> Transaction | None:
    """ACH reversal within the NACHA 5-banking-day window: creates reversing entries."""
    amt = p.debit_amount or p.amount
    return await core_banking.post(s, account_id=debit.id, dc="C", amount=amt, rail="adjustment", bai_code="210", description=f"ACH REVERSAL {p.reference} - {reason}"[:240], related_payment_id=p.id,
                                   rail_subtype="reversal", counterparty_name=p.payee_name, category="Vendor payment")


_ = (date, Decimal, clock)
