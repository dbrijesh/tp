"""Submitter edit rights and same-day modification (SPEC_ENHANCEMENTS NOTE-21, NOTE-22).
Until the first approval is recorded the submitter edits or deletes freely. After it, the only route back is "recall to draft", which clears approvals.
An approved ACH batch or wire can be amended on the same business day until it is released to PEP+ or PayPlus; any change resets approvals."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.domain.payments import service as svc
from app.domain.payments import statemachine as sm
from app.models.ops import ApprovalRequest
from app.models.payments import Payment

router = APIRouter(tags=["payments"])
EDITABLE = {"PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED"}  # before release to the network
MATERIAL = {"amount", "debit_account_id", "payee_id", "payee_account_id", "value_date", "currency", "credit_account_id", "one_time_payee"}
SAME_DAY_RAILS = ("ach_credit", "ach_debit", "wire_domestic", "wire_intl")


async def _mine(db: AsyncSession, ctx: Ctx, pid: str) -> Payment:
    p = await db.get(Payment, pid)
    if p is None or p.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Payment not found.")
    return p


async def _close_request(db: AsyncSession, p: Payment) -> None:
    for r in (await db.scalars(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id, ApprovalRequest.status.in_(("pending", "approved"))))).all():
        r.status = "cancelled"
    p.approvals_done, p.approvals_required, p.approved_at, p.approved_by = 0, 0, None, None


def _can_edit_in_place(p: Payment) -> bool:
    """True while nobody has approved yet: the submitter can then edit without a recall."""
    return p.status == "PENDING_APPROVAL" and (p.approvals_done or 0) == 0


@router.post("/payments/{pid}/recall-to-draft")
async def recall_to_draft(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-21: the submitter pulls a submitted item back to draft. Approvals are cleared; the item must be submitted again."""
    p = await _mine(db, ctx, pid)
    if p.created_by != ctx.user_id:
        raise AppError("FORBIDDEN", "Only the person who submitted this payment can recall it to draft.")
    if p.status not in EDITABLE:
        raise AppError("INVALID_TRANSITION", "Only a payment that has not been released to the bank can be recalled to draft.")
    await _close_request(db, p)
    await sm.transition(db, p, "DRAFT", ctx.user.display_name, "Recalled to draft by the submitter", ctx=ctx)
    await audit(db, ctx, "payment.recall_to_draft", "payment", p.id)
    return {"id": p.id, "status": p.status}


class AmendIn(BaseModel):
    changes: dict[str, Any]
    resubmit: bool = True


@router.post("/payments/{pid}/amend")
async def amend(pid: str, body: AmendIn, request: Request, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-21/22: edit an ACH batch item or wire that is still waiting for release, on the same business day. Changes reset approvals."""
    p = await _mine(db, ctx, pid)
    if p.rail not in SAME_DAY_RAILS:
        raise AppError("VALIDATION_ERROR", "Only ACH and wire payments can be amended after approval.")
    if p.created_by != ctx.user_id and not ctx.has("payments.admin"):
        raise AppError("FORBIDDEN", "Only the submitter can change this payment.")
    if p.status not in EDITABLE:
        raise AppError("INVALID_TRANSITION", "This payment has been released. Use recall for a wire or reversal for ACH.")
    if p.status != "PENDING_APPROVAL" and p.value_date and p.value_date < clock.today().isoformat():
        raise AppError("INVALID_TRANSITION", "Payments can only be amended on the business day they are due.")
    material = sorted(set(body.changes) & MATERIAL)
    in_place = _can_edit_in_place(p)
    before = {"amount": str(p.amount), "value_date": p.value_date, "memo": p.remittance_text}
    if not in_place:
        await _close_request(db, p)
        await sm.transition(db, p, "DRAFT", ctx.user.display_name, "Amended by the submitter: approvals reset", ctx=ctx)
    p, warns = await svc.update_draft(db, ctx, p, body.changes) if not in_place else await _edit_pending(db, ctx, p, body.changes)
    if body.resubmit and p.status == "DRAFT":
        p = await svc.submit(db, ctx, p, request)
    p.behaviour_json = {**(p.behaviour_json or {}), "amended": True, "amend_material": bool(material)}
    await audit(db, ctx, "payment.amended", "payment", p.id, before=before, after={"changes": sorted(body.changes), "material": bool(material), "status": p.status})
    return {"id": p.id, "status": p.status, "approvals_reset": not in_place, "material_change": bool(material), "warnings": warns}


async def _edit_pending(db: AsyncSession, ctx: Ctx, p: Payment, changes: dict) -> tuple[Payment, list[str]]:
    """No approval recorded yet: take it back to draft quietly, apply the edit and let the caller resubmit (the approval request is replaced, not stacked)."""
    await _close_request(db, p)
    await sm.transition(db, p, "DRAFT", ctx.user.display_name, "Edited by the submitter before the first approval", ctx=ctx)
    return await svc.update_draft(db, ctx, p, changes)
