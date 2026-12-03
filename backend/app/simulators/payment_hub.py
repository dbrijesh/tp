"""Payment hub simulator ("PayPlus", PaymentHubPort - SPEC 10, PAY-10, PAY-11).
Accepts validated messages, returns acks (1-5 s), completions after a configurable delay per rail, rejects with ISO reason codes (AC01, AM04, RR04...),
ACH returns (R01, R02, R03, R04, R10, R16, R29) and NOCs (C01-C03), and SWIFT gpi tracker events across 1-3 intermediary banks with fee deductions.
Magic amounts: .13 -> AC01, .14 -> AM04, .66 -> sanctions hit, .99 -> format reject."""
from __future__ import annotations

import os
import random
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.calendars import calendars
from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.models.payments import GpiEvent, Payment

rng = random.Random(11)
INTERMEDIARIES = [("Atlantic Correspondent Bank NA", "ACBKUS33"), ("Euro Clearing Bank AG", "ECBKDEFF"), ("Pacific Transfer Bank", "PTBKSGSG"), ("Global Settlement Bank plc", "GSBKGB2L")]
REJECT_REASONS = ["AC01", "AC03", "AM04", "RR04", "AC04", "BE04", "RC01"]
ACH_RETURN_CREDIT = ["R01", "R02", "R03", "R04", "R16"]
ACH_RETURN_DEBIT = ["R01", "R10", "R29", "R07", "R08"]
NOC_CODES = ["C01", "C02", "C03"]


class PaymentHubPort(Protocol):
    async def accept(self, s: AsyncSession, p: Payment) -> dict: ...
    async def tick(self, s: AsyncSession) -> int: ...


class HubConfig:
    def __init__(self) -> None:
        self.speed = float(os.environ.get("HUB_SPEED", "1"))
        self.reject_rate = 0.01
        self.ach_return_rate = 0.015
        self.noc_rate = 0.01
        # seconds until ack / completion per rail (demo-friendly; scaled by speed)
        self.ack = {"book": 0, "instant": 1, "wire_domestic": 3, "wire_intl": 5, "ach_credit": 4, "ach_debit": 4}
        self.complete = {"book": 0, "instant": 5, "wire_domestic": 45, "wire_intl": 120, "ach_credit": 150, "ach_debit": 150}
        self.return_delay = 90

    def d(self, table: dict, rail: str) -> float:
        return table.get(rail, 5) / max(self.speed, 0.01)


config = HubConfig()


def cents(p: Payment) -> int:
    return int((p.amount * 100) % 100)


def plan_outcome(p: Payment) -> dict:
    """Decide at transmission time what the network will do (deterministic for magic amounts)."""
    c = cents(p)
    plan: dict[str, Any] = {"outcome": "ok"}
    if c == 13:
        plan = {"outcome": "reject", "code": "AC01", "info": "Incorrect account number"}
    elif c == 14:
        plan = {"outcome": "reject", "code": "AM04", "info": "Insufficient funds at the beneficiary side"}
    elif rng.random() < config.reject_rate and p.rail in ("wire_domestic", "wire_intl", "instant"):
        code = rng.choice(REJECT_REASONS)
        plan = {"outcome": "reject", "code": code, "info": "Rejected by the receiving bank"}
    elif p.rail in ("ach_credit", "ach_debit") and not p.is_prenote:
        if rng.random() < config.ach_return_rate:
            plan["return"] = {"code": rng.choice(ACH_RETURN_CREDIT if p.rail == "ach_credit" else ACH_RETURN_DEBIT)}
        elif rng.random() < config.noc_rate:
            plan["noc"] = {"code": rng.choice(NOC_CODES)}
    return plan


def next_settlement(p: Payment) -> str:
    cal = calendars.calendar_for("ach")
    eff = p.effective_date or p.value_date
    from datetime import date

    d = date.fromisoformat(eff)
    if d <= clock.today():
        d = calendars.next_business_day(cal, clock.today()) if not p.same_day_ach else clock.today()
    return calendars.roll_forward(cal, d).isoformat()


async def accept(s: AsyncSession, p: Payment, sm) -> dict:  # noqa: ANN001
    """Called when a payment is transmitted: schedule the hub's responses in behaviour_json.hub."""
    now = utcnow()
    plan = plan_outcome(p)
    hub = {"plan": plan, "ack_at": (now + timedelta(seconds=config.d(config.ack, p.rail))).isoformat(), "complete_at": (now + timedelta(seconds=config.d(config.complete, p.rail))).isoformat(), "acked": False}
    if p.rail == "wire_intl":
        hops = rng.randint(1, 3)
        total = config.d(config.complete, p.rail)
        gpi = []
        for i in range(hops):
            name, bic = INTERMEDIARIES[(i + rng.randint(0, 3)) % len(INTERMEDIARIES)]
            gpi.append({"hop": i + 1, "bank": name, "bic": bic, "due": (now + timedelta(seconds=total * (i + 1) / (hops + 1))).isoformat(),
                        "fee": str(Decimal(rng.randint(1500, 3000)) / 100) if (p.charges or "SHA") != "OUR" and i < hops - 1 else "0", "done": False})
        hub["gpi"] = gpi
    if p.rail in ("ach_credit", "ach_debit"):
        p.settlement_date = next_settlement(p)
    b = dict(p.behaviour_json or {})
    b["hub"] = hub
    p.behaviour_json = b
    return hub


def _due(iso: str | None) -> bool:
    return bool(iso) and utcnow().isoformat() >= iso


async def tick(s: AsyncSession, sm, ledger, limit: int = 200) -> int:  # noqa: ANN001
    """Advance in-flight payments: ack -> complete (post ledger) -> optional return / NOC; append gpi hops as they come due."""
    from app.models.accounts import Account

    n = 0
    pending_return = and_(Payment.status == "COMPLETED", func.json_extract(Payment.behaviour_json, "$.hub.return_at").is_not(None),
                          func.json_extract(Payment.behaviour_json, "$.hub.returned").is_(None))
    rows = (await s.scalars(select(Payment).where(or_(Payment.status.in_(("TRANSMITTED", "ACKNOWLEDGED")), pending_return),
                                                  Payment.rail.in_(("wire_domestic", "wire_intl", "instant", "ach_credit", "ach_debit", "book")))
                            .order_by(Payment.transmitted_at).limit(limit))).all()
    for p in rows:
        hub = (p.behaviour_json or {}).get("hub")
        if not hub:
            continue
        plan = hub.get("plan", {})
        changed = False
        for g in hub.get("gpi", []):
            if not g["done"] and _due(g["due"]):
                s.add(GpiEvent(id=uuid7(), payment_id=p.id, hop=g["hop"], bank_name=g["bank"], bic=g["bic"], status="ACSP", fee_deducted=Decimal(g["fee"]) if g["fee"] != "0" else None,
                               currency=p.currency, note=f"Forwarded by {g['bank']}"))
                g["done"] = True
                changed = True
        if p.status == "TRANSMITTED" and _due(hub["ack_at"]):
            if plan.get("outcome") == "reject":
                p.reject_code = plan["code"]
                await sm.transition(s, p, "REJECTED_BY_BANK", "payment hub", f"Rejected by the payment hub: {plan['code']} - {plan.get('info')}", {"iso_reason": plan["code"]})
                debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
                if debit and p.rail in ("wire_domestic", "wire_intl", "instant"):
                    await ledger.post_return(s, p, plan["code"], debit)  # funds posted at transmission come back
                    p.behaviour_json = {**(p.behaviour_json or {}), "debit_returned": True}
                n += 1
                continue
            await sm.transition(s, p, "ACKNOWLEDGED", "payment hub", "Acknowledged by the network", {"ack": True})
            hub["acked"] = True
            changed = True
            n += 1
        if p.status in ("TRANSMITTED", "ACKNOWLEDGED") and hub.get("acked") and _due(hub["complete_at"]):
            ok = await _complete(s, p, hub, sm, ledger)
            n += 1 if ok else 0
            changed = True
        elif p.status == "COMPLETED" and plan.get("return") and not hub.get("returned") and _due(hub.get("return_at")):
            debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
            code = plan["return"]["code"]
            p.return_code = code
            if debit:
                await ledger.post_return(s, p, code, debit)
            hub["returned"] = True
            await sm.transition(s, p, "RETURNED", "payment hub", f"Returned by the receiving bank: {code}", {"return_code": code})
            await _return_notices(s, p, code)
            changed = True
            n += 1
        if changed:
            p.behaviour_json = {**(p.behaviour_json or {}), "hub": hub}
    return n


async def _complete(s: AsyncSession, p: Payment, hub: dict, sm, ledger) -> bool:  # noqa: ANN001
    from app.models.accounts import Account

    debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
    if p.rail == "ach_credit" and debit is not None:  # ACH credits are posted on the settlement date
        await ledger.post_debit(s, p, debit)
        await ledger.post_fee(s, p, debit)
    elif p.rail == "ach_debit":
        await ledger.post_credit(s, p)
        if debit:
            await ledger.post_fee(s, p, debit)
    elif debit is not None and p.rail in ("wire_domestic", "wire_intl", "instant"):
        await ledger.post_fee(s, p, debit)
    plan = hub.get("plan", {})
    if p.rail == "wire_intl":
        s.add(GpiEvent(id=uuid7(), payment_id=p.id, hop=99, bank_name=(p.one_time_payee_json or {}).get("bank_name") or "Beneficiary bank", bic=(p.one_time_payee_json or {}).get("bic"), status="ACCC",
                       note="Credit confirmed to the beneficiary", currency=p.currency))
    await sm.transition(s, p, "COMPLETED", "payment hub", "Completed", {"completion": True})
    if plan.get("return"):
        hub["return_at"] = (utcnow() + timedelta(seconds=config.return_delay / max(config.speed, 0.01))).isoformat()
    if plan.get("noc") and not hub.get("noc_sent"):
        code = plan["noc"]["code"]
        p.noc_code = code
        hub["noc_sent"] = True
        await _noc_notice(s, p, code)
    return True


def noc_corrections(p: Payment, code: str) -> dict:
    """What the receiving bank says the entry should have said (simulated corrected data)."""
    b = p.one_time_payee_json or {}
    new_acct = f"{rng.randint(10**8, 10**9 - 1)}"
    new_aba = "021000021"
    return {"C01": {"account_number": new_acct}, "C02": {"routing_number": new_aba}, "C03": {"routing_number": new_aba, "account_number": new_acct},
            "C04": {"name": (b.get("name") or "").upper()[:22] + " (corrected)"}}.get(code, {})


async def _noc_notice(s: AsyncSession, p: Payment, code: str) -> None:
    from app.domain.alerts import service as alerts
    from app.models.platform import Document
    from app.seed.ref_data import NOC_CODES as NOC_TEXT

    p.behaviour_json = {**(p.behaviour_json or {}), "noc": {"code": code, "corrected": noc_corrections(p, code), "applied": False}}

    s.add(Document(id=uuid7(), company_id=p.company_id, kind="noc", title=f"Notification of change {code} for {p.payee_name}", document_date=clock.today().isoformat(),
                   body_text=f"{NOC_TEXT.get(code, code)}. Update the payee's details before the next payment. Payment {p.reference}.", related_json={"payment_id": p.id, "code": code}))
    await alerts.emit(s, "pay.noc", p.company_id, user_ids=[p.created_by] if p.created_by else None, title=f"NOC {code} received for {p.payee_name}", body=NOC_TEXT.get(code),
                      link=f"/payments/{p.id}", dedupe_key=f"noc:{p.id}")


async def _return_notices(s: AsyncSession, p: Payment, code: str) -> None:
    from app.models.platform import Document
    from app.seed.ref_data import ACH_RETURNS

    s.add(Document(id=uuid7(), company_id=p.company_id, kind="returned_item", title=f"Returned payment {p.reference} ({code})", document_date=clock.today().isoformat(),
                   body_text=f"{ACH_RETURNS.get(code, code)}. Payment {p.reference} to {p.payee_name} for {p.amount:,.2f} {p.currency} was returned.", related_json={"payment_id": p.id, "code": code}))


_ = uuid
