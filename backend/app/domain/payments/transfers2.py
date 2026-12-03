"""Transfer modes and views (SPEC_ENHANCEMENTS NOTE-07, NOTE-10, NOTE-11): one-to-many, many-to-one, the failed/scheduled/recurring views, retry, and approval controls.
Single, loan and many-to-many grids stay in templates_router (XFER-01..04)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.types import uuid7
from app.domain.alerts import service as alerts
from app.domain.payments import service as svc
from app.domain.payments import statemachine as sm
from app.domain.payments.templates_router import transfer_body, TransferIn
from app.models.accounts import Account, AccountBalance
from app.models.payments import Payment, RecurringSeries

router = APIRouter(tags=["transfers"])
MODES = ("single", "one_to_many", "many_to_one", "loan", "cross_entity", "cross_currency")
FAILED_STATUSES = ("REJECTED_BY_BANK", "FORMAT_REJECTED", "EXPIRED", "REJECTED_BY_APPROVER", "REVERSED")


# ---- controls (NOTE-11) -------------------------------------------------------------------------------------------------------------
def _dec(v) -> Decimal | None:  # noqa: ANN001
    try:
        return Decimal(str(v)) if v not in (None, "") else None
    except InvalidOperation:
        return None


def controls(settings: dict) -> dict:
    return settings.get("transfer_controls") or {}


def approval_needed(settings: dict, mode: str, amount: Decimal, cross_entity: bool) -> bool | None:
    """True/False when a company control decides it; None when no control is set for this mode (the approval rules decide, as before)."""
    c = controls(settings)
    if cross_entity and c.get("intercompany_dual_control"):
        return True
    m = c.get(mode)
    if not m:
        return None
    rule = m.get("approval", "always")
    if rule == "never":
        return False
    if rule == "above":
        t = _dec(m.get("threshold"))
        return True if t is None else amount > t
    return True


def mode_of(p: Payment, same_entity: bool) -> str:
    if (p.behaviour_json or {}).get("transfer_mode") in MODES:
        return p.behaviour_json["transfer_mode"]
    if p.payment_type == "loan":
        return "loan"
    if p.payment_subtype == "cross_currency":
        return "cross_currency"
    return "single" if same_entity else "cross_entity"


async def _entities_match(s: AsyncSession, debit_id: str | None, credit_id: str | None) -> bool:
    if not debit_id or not credit_id:
        return True
    d, c = await s.get(Account, debit_id), await s.get(Account, credit_id)
    return not (d and c and d.legal_entity_id != c.legal_entity_id)


async def notify_large(s: AsyncSession, ctx: Ctx, p: Payment) -> None:
    t = _dec(controls(ctx.settings).get("notify_threshold"))
    if t is not None and p.amount >= t:
        await alerts.emit(s, "xfer.large", p.company_id, title=f"Transfer {p.reference} for {p.amount:,.2f} {p.currency} was submitted", link=f"/payments/{p.id}", dedupe_key=f"xl:{p.id}")


@router.get("/transfer-controls")
async def get_controls(ctx: Ctx = Depends(require("transfers.view"))):
    """Read the current controls. Changing them goes through PATCH /company-settings (dual administration) with the key `transfer_controls`."""
    return {"controls": controls(ctx.settings), "modes": MODES}


class ControlCheck(BaseModel):
    mode: str
    amount: str
    cross_entity: bool = False


@router.post("/transfer-controls/check")
async def check_controls(body: ControlCheck, ctx: Ctx = Depends(require("transfers.view"))):
    if body.mode not in MODES:
        raise AppError("VALIDATION_ERROR", f"Mode must be one of {', '.join(MODES)}.")
    need = approval_needed(ctx.settings, body.mode, Decimal(body.amount), body.cross_entity)
    return {"approval_required": need, "decided_by": "company control" if need is not None else "approval rules"}


# ---- modes (NOTE-07) --------------------------------------------------------------------------------------------------------------------
class Leg(BaseModel):
    account_id: str
    amount: str | None = None
    memo: str | None = Field(default=None, max_length=140)
    sweep: str | None = Field(default=None, pattern="^(full_available|above_target)$")  # many-to-one only
    target: str | None = None


class FanIn(BaseModel):
    legs: list[Leg] = Field(min_length=1, max_length=200)
    one_account_id: str  # 1-M: the funding account; M-1: the receiving account
    value_date: date | None = None
    submit: bool = False
    skip_errors: bool = True
    name: str | None = None


async def _make(db: AsyncSession, ctx: Ctx, request: Request, mode: str, set_id: str, debit: str, credit: str, amount: Decimal, memo: str | None, vd: date | None, submit: bool) -> Payment:
    d, c = await db.get(Account, debit), await db.get(Account, credit)
    t = TransferIn(kind="internal", debit_account_id=debit, credit_account_id=credit, amount=format(amount, "f"), value_date=vd, remittance_text=memo)
    body = transfer_body(t, d.currency, c.currency)
    body["behaviour"] = {"transfer_mode": mode, "transfer_set_id": set_id}
    p, _ = await svc.create(db, ctx, body)
    need = approval_needed(ctx.settings, mode if await _entities_match(db, debit, credit) else "cross_entity", amount, not await _entities_match(db, debit, credit))
    p.behaviour_json = {**(p.behaviour_json or {}), "control_no_approval": need is False}
    if submit:
        p = await svc.submit(db, ctx, p, request)
        await notify_large(db, ctx, p)
    return p


async def _fan(db: AsyncSession, ctx: Ctx, request: Request, body: FanIn, mode: str) -> dict:
    set_id = uuid7()
    made, errors, seen = [], [], set()
    one = await db.get(Account, body.one_account_id)
    if one is None or one.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Account not found.")
    ctx.need("transfers.initiate", one.id) if mode == "one_to_many" else None
    for i, leg in enumerate(body.legs, start=1):
        try:
            other = await db.get(Account, leg.account_id)
            if other is None or other.company_id not in ctx.company_ids:
                raise AppError("NOT_FOUND", "Account not found.")
            if other.id == one.id or leg.account_id in seen:
                raise AppError("VALIDATION_ERROR", "Each account can appear once, and not as both sides.")
            seen.add(leg.account_id)
            if mode == "many_to_one":
                ctx.need("transfers.initiate", other.id)
                bal = await db.get(AccountBalance, other.id)
                avail = bal.current_available if bal else Decimal(0)
                if leg.sweep == "full_available":
                    amt = avail
                elif leg.sweep == "above_target":
                    tgt = _dec(leg.target)
                    if tgt is None:
                        raise AppError("VALIDATION_ERROR", "Give the target balance to keep.")
                    amt = avail - tgt
                else:
                    amt = _dec(leg.amount) or Decimal(0)
                if amt <= 0:
                    raise AppError("VALIDATION_ERROR", "Nothing to move: the amount is zero or the balance is not above the target.")
                debit, credit = other.id, one.id
            else:
                amt = _dec(leg.amount)
                if amt is None or amt <= 0:
                    raise AppError("VALIDATION_ERROR", "Enter an amount above zero.")
                debit, credit = one.id, other.id
            async with db.begin_nested():
                p = await _make(db, ctx, request, mode, set_id, debit, credit, amt, leg.memo, body.value_date, body.submit)
            made.append({"line": i, "payment_id": p.id, "reference": p.reference, "amount": format(p.amount, "f"), "status": p.status})
        except AppError as e:
            if not body.skip_errors:
                raise
            errors.append({"line": i, "account_id": leg.account_id, "reason": e.message})
    await audit(db, ctx, f"transfer.{mode}", "transfer_set", set_id, after={"created": len(made), "errors": len(errors)})
    return {"set_id": set_id, "mode": mode, "created": made, "errors": errors, "total": format(sum((Decimal(m["amount"]) for m in made), Decimal(0)), "f")}


@router.post("/transfers/one-to-many")
async def one_to_many(body: FanIn, request: Request, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-07 1-M: one funding account, many destinations, each with its own amount and memo."""
    return await _fan(db, ctx, request, body, "one_to_many")


@router.post("/transfers/many-to-one")
async def many_to_one(body: FanIn, request: Request, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-07 M-1: many sources sweep into one account; each source gives an amount, its full available balance, or the balance above a target."""
    return await _fan(db, ctx, request, body, "many_to_one")


@router.get("/transfers/sets/{set_id}")
async def get_set(set_id: str, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = [p for p in (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.rail == "book"))).all() if (p.behaviour_json or {}).get("transfer_set_id") == set_id]
    return {"set_id": set_id, "items": [{"id": p.id, "reference": p.reference, "status": p.status, "amount": format(p.amount, "f"), "debit_account_id": p.debit_account_id, "credit_account_id": p.credit_account_id} for p in rows],
            "total": format(sum((p.amount for p in rows), Decimal(0)), "f")}


# ---- views (NOTE-10) -----------------------------------------------------------------------------------------------------------------------
@router.get("/transfers/views/{tab}")
async def view(tab: str, from_account_id: str | None = None, to_account_id: str | None = None, mode: str | None = None, min_amount: str | None = None, max_amount: str | None = None,
               created_by: str | None = None, limit: int = Query(200, le=500), ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Scheduled, recurring, pending approval, completed, failed and cancelled transfers on one endpoint; failed rows say why and what to do."""
    if tab not in ("scheduled", "recurring", "pending", "completed", "failed", "cancelled"):
        raise AppError("NOT_FOUND", "Unknown tab.")
    today = clock.today().isoformat()
    if tab == "recurring":
        rows = (await db.scalars(select(RecurringSeries).where(RecurringSeries.company_id.in_(ctx.company_ids), RecurringSeries.kind == "transfer").order_by(RecurringSeries.next_run_date))).all()
        return {"tab": tab, "items": [{"id": r.id, "name": r.name, "status": r.status, "next_run_date": r.next_run_date, "generated": r.generated_count, "end_rule": r.end_rule_json,
                                       "remaining": max((r.end_rule_json or {}).get("count", 0) - r.generated_count, 0) if (r.end_rule_json or {}).get("count") else None} for r in rows]}
    q = select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.rail == "book").order_by(Payment.value_date.desc()).limit(limit)
    q = {"scheduled": q.where(Payment.status.in_(("SCHEDULED", "APPROVED", "PENDING_RELEASE")), Payment.value_date > today), "pending": q.where(Payment.status == "PENDING_APPROVAL"),
         "completed": q.where(Payment.status == "COMPLETED"), "failed": q.where(Payment.status.in_(FAILED_STATUSES)), "cancelled": q.where(Payment.status.in_(("CANCELLED", "DELETED")))}[tab]
    if from_account_id:
        q = q.where(Payment.debit_account_id == from_account_id)
    if to_account_id:
        q = q.where(Payment.credit_account_id == to_account_id)
    if created_by:
        q = q.where(Payment.created_by == created_by)
    if min_amount:
        q = q.where(Payment.amount >= Decimal(min_amount))
    if max_amount:
        q = q.where(Payment.amount <= Decimal(max_amount))
    items = []
    for p in (await db.scalars(q)).all():
        m = (p.behaviour_json or {}).get("transfer_mode", "single")
        if mode and m != mode:
            continue
        row = {"id": p.id, "reference": p.reference, "status": p.status, "amount": format(p.amount, "f"), "currency": p.currency, "value_date": p.value_date, "mode": m,
               "debit_account_id": p.debit_account_id, "credit_account_id": p.credit_account_id, "created_by": p.created_by, "set_id": (p.behaviour_json or {}).get("transfer_set_id")}
        if tab == "failed":
            row["reason"] = p.status_reason or p.status.replace("_", " ").title()
            row["action"] = "redate" if p.status == "EXPIRED" else "retry"
        items.append(row)
    return {"tab": tab, "items": items}


@router.post("/transfers/{pid}/retry")
async def retry(pid: str, request: Request, value_date: date | None = None, ctx: Ctx = Depends(require("transfers.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Failed transfer: copy it into a new draft (optionally on a new date) and submit. Expired items are re-dated in place."""
    p = await db.get(Payment, pid)
    if p is None or p.company_id not in ctx.company_ids or p.rail != "book":
        raise AppError("NOT_FOUND", "Transfer not found.")
    ctx.need("transfers.initiate", p.debit_account_id)
    if p.status not in FAILED_STATUSES:
        raise AppError("INVALID_TRANSITION", "Only failed transfers can be retried.")
    if p.status == "EXPIRED":
        p.value_date = p.effective_date = (value_date or clock.today()).isoformat()
        await sm.transition(db, p, "DRAFT", ctx.user.display_name, "Re-dated for retry", ctx=ctx)
        new = p
    else:
        new, _ = await svc.copy(db, ctx, p)
        if value_date:
            new.value_date = new.effective_date = value_date.isoformat()
        new.behaviour_json = {**(new.behaviour_json or {}), "retry_of": p.id}
    new = await svc.submit(db, ctx, new, request)
    await audit(db, ctx, "transfer.retry", "payment", p.id, after={"new": new.id})
    return {"id": new.id, "reference": new.reference, "status": new.status}
