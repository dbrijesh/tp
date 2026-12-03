"""Control-panel scenarios for payments (SPEC 10): return an ACH payment, send a NOC, push a gpi update, inbound RfP, force hub outcomes."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.domain.payments import ledger, statemachine as sm
from app.models.accounts import Account
from app.models.identity import Company
from app.models.payments import GpiEvent, Payment, RfpRequest
from app.simulators import payment_hub
from app.simulators.control import register_scenario


async def _pay(s: AsyncSession, p: dict) -> Payment:
    ref = p.get("reference")
    q = select(Payment).where(Payment.reference == ref) if ref else select(Payment).where(Payment.rail == p.get("rail", "ach_credit"), Payment.status == "COMPLETED").order_by(Payment.completed_at.desc()).limit(1)
    row = await s.scalar(q)
    if row is None:
        raise AppError("NOT_FOUND", "No matching payment. Pass {\"reference\": \"PAY-...\"}.")
    return row


async def return_ach(s: AsyncSession, p: dict) -> dict:
    pay = await _pay(s, {"rail": "ach_credit", **p})
    code = p.get("code", "R03")
    if pay.status != "COMPLETED":
        raise AppError("INVALID_TRANSITION", "Only completed ACH payments can be returned.")
    debit = await s.get(Account, pay.debit_account_id)
    pay.return_code = code
    await ledger.post_return(s, pay, code, debit)
    await sm.transition(s, pay, "RETURNED", "payment hub", f"Returned by the receiving bank: {code}", {"return_code": code})
    await payment_hub._return_notices(s, pay, code)
    return {"reference": pay.reference, "status": pay.status, "code": code}


async def send_noc(s: AsyncSession, p: dict) -> dict:
    pay = await _pay(s, {"rail": "ach_credit", **p})
    code = p.get("code", "C01")
    pay.noc_code = code
    await payment_hub._noc_notice(s, pay, code)
    return {"reference": pay.reference, "noc": code, "corrected": (pay.behaviour_json or {}).get("noc", {}).get("corrected")}


async def gpi_update(s: AsyncSession, p: dict) -> dict:
    pay = await _pay(s, {"rail": "wire_intl", **p})
    n = len((await s.scalars(select(GpiEvent).where(GpiEvent.payment_id == pay.id))).all())
    name, bic = payment_hub.INTERMEDIARIES[n % len(payment_hub.INTERMEDIARIES)]
    s.add(GpiEvent(id=uuid7(), payment_id=pay.id, hop=n + 1, bank_name=name, bic=bic, status="ACSP", fee_deducted=Decimal("22.50"), currency=pay.currency, note=f"Forwarded by {name}"))
    return {"reference": pay.reference, "hop": n + 1, "bank": name}


async def inbound_rfp(s: AsyncSession, p: dict) -> dict:
    co = await s.scalar(select(Company).where(Company.short_code == p.get("company", "northwind")))
    acct = await s.scalar(select(Account).where(Account.company_id == co.id, Account.account_subtype == "operating", Account.currency == "USD").limit(1))
    r = RfpRequest(id=uuid7(), company_id=co.id, direction="IN", network=p.get("network", "RTP"), counterparty_name=p.get("from", "Aurora Retail Group"), account_id=acct.id,
                   amount=Decimal(str(p.get("amount", 18250))), message="Invoice 77120", expires_at=utcnow() + timedelta(hours=24), status="pending", reference=f"RFP-{uuid7()[-8:].upper()}",
                   details_json={"routing_number": "021000021", "account_number": "7700123456", "bank_name": "Counterparty bank"})
    s.add(r)
    await alerts.emit(s, "pay.needs_approval", co.id, title=f"Request for payment received from {r.counterparty_name}: {r.amount:,.2f} USD", link="/payments/rfp")
    return {"rfp_id": r.id, "reference": r.reference}


async def complete_now(s: AsyncSession, p: dict) -> dict:
    """Skip the hub delays: ack + complete every in-flight payment right now."""
    for pay in (await s.scalars(select(Payment).where(Payment.status.in_(("TRANSMITTED", "ACKNOWLEDGED"))))).all():
        hub = (pay.behaviour_json or {}).get("hub")
        if hub:
            hub["ack_at"] = hub["complete_at"] = (utcnow() - timedelta(seconds=1)).isoformat()
            pay.behaviour_json = {**pay.behaviour_json, "hub": hub}
    n = await payment_hub.tick(s, sm, ledger)
    n += await payment_hub.tick(s, sm, ledger)
    return {"advanced": n, "as_of": clock.now().isoformat()}


register_scenario("return_ach", "Payments", "Return an ACH payment (R03 by default; pass reference/code)", return_ach)
register_scenario("send_noc", "Payments", "Send an ACH notification of change (C01 by default)", send_noc)
register_scenario("gpi_update", "Payments", "Push a SWIFT gpi tracker update", gpi_update)
register_scenario("inbound_rfp", "Payments", "Receive a request for payment (RTP)", inbound_rfp)
register_scenario("complete_now", "Payments", "Complete all in-flight payments now (skip hub delays)", complete_now)
