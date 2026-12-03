"""Payment status machine shared by all rails (SPEC 6.8). Every transition writes a payment_event with actor, timestamp, reason and payload."""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.payments import Payment, PaymentEvent

# from -> allowed targets
TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"PENDING_APPROVAL", "APPROVED", "DELETED", "CANCELLED"},
    "PENDING_APPROVAL": {"DRAFT", "APPROVED", "PENDING_RELEASE", "REJECTED_BY_APPROVER", "EXPIRED", "CANCELLED", "SCHEDULED", "SCREENING"},
    "APPROVED": {"DRAFT", "PENDING_RELEASE", "SCHEDULED", "SCREENING", "CANCELLED"},
    "PENDING_RELEASE": {"DRAFT", "SCHEDULED", "SCREENING", "CANCELLED", "REJECTED_BY_APPROVER"},
    "SCHEDULED": {"DRAFT", "SCREENING", "CANCELLED"},
    "SCREENING": {"ON_HOLD", "VALIDATING", "REJECTED_BY_BANK"},
    "ON_HOLD": {"SCREENING", "VALIDATING", "CANCELLED", "REJECTED_BY_BANK"},
    "VALIDATING": {"AWAITING_TRANSMISSION", "FORMAT_REJECTED"},
    "FORMAT_REJECTED": {"PENDING_APPROVAL", "APPROVED", "VALIDATING", "CANCELLED", "DRAFT"},
    "AWAITING_TRANSMISSION": {"TRANSMITTED", "FORMAT_REJECTED"},
    "TRANSMITTED": {"ACKNOWLEDGED", "COMPLETED", "REJECTED_BY_BANK", "RECALLED"},
    "ACKNOWLEDGED": {"COMPLETED", "REJECTED_BY_BANK", "RETURNED", "RECALLED"},
    "COMPLETED": {"RETURNED", "REVERSED", "RECALLED"},
    "EXPIRED": {"PENDING_APPROVAL", "DRAFT", "DELETED"},
    "REJECTED_BY_APPROVER": {"DRAFT", "DELETED"},
    "REJECTED_BY_BANK": set(),
    "CANCELLED": set(),
    "DELETED": set(),
    "RETURNED": set(),
    "REVERSED": set(),
    "RECALLED": set(),
}
TERMINAL = {s for s, t in TRANSITIONS.items() if not t}

ALERT_FOR = {"PENDING_APPROVAL": "pay.submitted", "APPROVED": "pay.approved", "REJECTED_BY_APPROVER": "pay.rejected", "REJECTED_BY_BANK": "pay.rejected",
             "TRANSMITTED": "pay.transmitted", "COMPLETED": "pay.completed", "RETURNED": "pay.returned", "FORMAT_REJECTED": "pay.format_rejected", "RECALLED": "pay.recalled"}
NOTIFY_INITIATOR = {"REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "FORMAT_REJECTED", "RETURNED", "COMPLETED", "EXPIRED", "APPROVED"}


def can_transition(frm: str, to: str) -> bool:
    return to in TRANSITIONS.get(frm, set())


async def transition(s: AsyncSession, p: Payment, to: str, actor: str, reason: str | None = None, payload: dict[str, Any] | None = None, notify: bool = True,
                     ctx: Any = None) -> Payment:
    """Move a payment to a new status. Raises INVALID_TRANSITION for anything not in the machine."""
    frm = p.status
    if frm == to:
        return p
    if not can_transition(frm, to):
        raise AppError("INVALID_TRANSITION", f"A payment in status {frm.replace('_', ' ').title()} cannot move to {to.replace('_', ' ').title()}.", {"from": frm, "to": to})
    p.status = to
    p.status_reason = reason
    p.version += 1
    p.updated_at = utcnow()
    now = utcnow()
    if to == "PENDING_APPROVAL" and p.submitted_at is None:
        p.submitted_at = now
    if to == "TRANSMITTED":
        p.transmitted_at = now
    if to == "COMPLETED":
        p.completed_at = now
    if to == "RETURNED":
        p.returned_at = now
    s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=now, from_status=frm, to_status=to, actor=actor, reason=reason, payload_json=payload or {}))
    await audit(s, ctx, f"payment.{to.lower()}", "payment", p.id, before={"status": frm}, after={"status": to, "reference": p.reference, "amount": str(p.amount), "currency": p.currency},
                reason=reason, company_id=p.company_id, actor_type="system" if actor == "system" else None)
    bus.publish("payment.status_changed", {"company_id": p.company_id, "payment_id": p.id, "reference": p.reference, "from": frm, "to": to, "amount": str(p.amount), "currency": p.currency,
                                           "rail": p.rail, "payee": p.payee_name})
    if notify:
        code = ALERT_FOR.get(to)
        if to == "ON_HOLD" and p.hold_type in ("fraud", "sanctions", "callback", "cool_off"):
            code = "pay.held_fraud"
        if p.rail == "book" and to in ("REJECTED_BY_BANK", "FORMAT_REJECTED", "EXPIRED", "REVERSED") and (p.recurring_series_id or p.entry_mode in ("import", "recurring", "batch") or p.value_date > p.created_at.date().isoformat()):
            await alerts.emit(s, "xfer.failed", p.company_id, user_ids=[p.created_by] if p.created_by else None, title=f"Transfer failed: {p.reference} {p.amount:,.2f} {p.currency}",
                              body=reason, link=f"/transfers?tab=failed", dedupe_key=f"xf:{p.id}:{to}")
        if code:
            ids = [p.created_by] if (to in NOTIFY_INITIATOR and p.created_by) else None
            await alerts.emit(s, code, p.company_id, user_ids=ids, title=_title(p, to), body=reason, link=f"/payments/{p.id}", extra={"amount": p.amount},
                              dedupe_key=f"pay:{p.id}:{to}")
    return p


def _title(p: Payment, to: str) -> str:
    amt = f"{p.amount:,.2f} {p.currency}"
    who = f" to {p.payee_name}" if p.payee_name else ""
    return {"PENDING_APPROVAL": f"Payment submitted: {p.reference} {amt}{who}", "APPROVED": f"Payment approved: {p.reference} {amt}{who}",
            "REJECTED_BY_APPROVER": f"Payment rejected: {p.reference} {amt}{who}", "REJECTED_BY_BANK": f"Payment rejected by the bank: {p.reference} {amt}{who}",
            "TRANSMITTED": f"Payment transmitted: {p.reference} {amt}{who}", "COMPLETED": f"Payment completed: {p.reference} {amt}{who}",
            "RETURNED": f"Payment returned: {p.reference} {amt}{who}", "FORMAT_REJECTED": f"Payment needs repair: {p.reference} {amt}{who}",
            "RECALLED": f"Payment recalled: {p.reference} {amt}{who}", "ON_HOLD": f"Payment on hold: {p.reference} {amt}{who}"}.get(to, f"Payment {to.lower()}: {p.reference}")
