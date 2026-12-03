"""Stop payment extensions (SPEC_ENHANCEMENTS NOTE-01, NOTE-02): multiple stops with per-line validation, ACH stops, expiry view, bulk renew, release.
Single and range placement through POST /stop-payments still works; this adds the batch grid and the management views."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.pospay.router import _acct, _stop_fee
from app.models.accounts import Account
from app.models.ops import CheckIssue, StopPayment
from app.simulators import core_banking

router = APIRouter(tags=["stops"])
REASONS = ("lost", "stolen", "duplicate", "disputed", "other")
MAX_LINES = 100


class StopLine(BaseModel):
    account_id: str
    check_number: str
    amount: str | None = None
    payee: str | None = Field(default=None, max_length=120)
    issue_date: str | None = None
    reason_code: str = "other"
    tolerance: str | None = None


class MultiStopIn(BaseModel):
    lines: list[StopLine] = Field(min_length=1, max_length=MAX_LINES)
    duration_months: int = 6
    auto_renew: bool = False


def _dec(v: str | None, what: str) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        d = Decimal(v)
    except InvalidOperation as e:
        raise AppError("VALIDATION_ERROR", f"{what} is not a number.") from e
    if d < 0:
        raise AppError("VALIDATION_ERROR", f"{what} cannot be negative.")
    return d


async def _already_paid(db: AsyncSession, account_id: str, num: str) -> bool:
    return bool(await db.scalar(select(func.count()).select_from(CheckIssue).where(CheckIssue.account_id == account_id, CheckIssue.check_number == num, CheckIssue.status == "paid")))


def _expiry(months: int, base: str | None = None) -> str:
    start = clock.today()
    if base and base > start.isoformat():
        start = start.fromisoformat(base)
    return (start + timedelta(days=30 * months)).isoformat()


@router.post("/stop-payments/multiple")
async def multiple_stop(body: MultiStopIn, ctx: Ctx = Depends(require("stop.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-01: up to 100 unrelated checks in one request. Each line stands alone: a bad line is listed as rejected and the rest are placed."""
    if body.duration_months not in (6, 12):
        raise AppError("VALIDATION_ERROR", "Duration must be 6 or 12 months.")
    fee = await _stop_fee(db, ctx)
    rid, accepted, rejected = uuid7(), [], []
    seen: set[tuple[str, str]] = set()
    for i, ln in enumerate(body.lines, start=1):
        try:
            if not ln.check_number.isdigit() or len(ln.check_number) > 12:
                raise AppError("VALIDATION_ERROR", "The check number must be 1 to 12 digits.")
            if ln.reason_code not in REASONS:
                raise AppError("VALIDATION_ERROR", f"Reason must be one of {', '.join(REASONS)}.")
            if (ln.account_id, ln.check_number) in seen:
                raise AppError("VALIDATION_ERROR", "This check appears twice in the request.")
            a = await _acct(db, ctx, ln.account_id, "stop.initiate")
            if a.account_type not in ("demand_deposit", "structured"):
                raise AppError("VALIDATION_ERROR", "Stop payments can only be placed on checking accounts.")
            if await db.scalar(select(StopPayment.id).where(StopPayment.account_id == a.id, StopPayment.check_from == ln.check_number, StopPayment.status == "active")):
                raise AppError("CONFLICT", "An active stop already exists for this check.")
            amount, tol = _dec(ln.amount, "Amount"), _dec(ln.tolerance, "Tolerance")
            seen.add((ln.account_id, ln.check_number))
            sp = StopPayment(id=uuid7(), company_id=a.company_id, account_id=a.id, check_from=ln.check_number, amount=amount, amount_tolerance=tol, reason=ln.reason_code, reason_code=ln.reason_code,
                             payee=ln.payee, issue_date=ln.issue_date, duration_months=body.duration_months, auto_renew=body.auto_renew, kind="multi", request_id=rid, host_status="Pending",
                             expires_at=_expiry(body.duration_months), fee=fee, created_by=ctx.user_id)
            async with db.begin_nested():  # a failure on one line must not undo the others
                db.add(sp)
                await db.flush()
                await core_banking.post(db, account_id=a.id, dc="D", amount=fee, rail="fee", bai_code="481", description=f"STOP PAYMENT FEE #{ln.check_number}", category="Bank fee", customer_ref=sp.id[:8])
            accepted.append({"line": i, "id": sp.id, "check_number": ln.check_number, "already_paid": await _already_paid(db, a.id, ln.check_number)})
        except AppError as e:
            rejected.append({"line": i, "check_number": ln.check_number, "reason": e.message})
    await audit(db, ctx, "stop_payment.multiple", "stop_payment", rid, after={"accepted": len(accepted), "rejected": len(rejected)})
    return {"request_id": rid, "accepted": accepted, "rejected": rejected, "fee_each": format(fee, "f"), "fee_total": format(fee * len(accepted), "f")}


class AchStopIn(BaseModel):
    account_id: str
    company_id_ach: str = Field(pattern=r"^[A-Za-z0-9]{10}$")
    amount: str | None = None
    date_from: str
    date_to: str
    reason: str = Field(min_length=3, max_length=120)


@router.post("/stop-payments/ach")
async def ach_stop(body: AchStopIn, ctx: Ctx = Depends(require("stop.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-01 ACH stop: blocks future debits by company ID, amount and date range. Feeds the ACH authorization engine as a block rule (NOTE-16)."""
    a = await _acct(db, ctx, body.account_id, "stop.initiate")
    if body.date_to < body.date_from:
        raise AppError("VALIDATION_ERROR", "The end date must be on or after the start date.")
    fee = await _stop_fee(db, ctx)
    sp = StopPayment(id=uuid7(), company_id=a.company_id, account_id=a.id, check_from="ACH", amount=_dec(body.amount, "Amount"), reason=body.reason, duration_months=6, kind="ach", host_status="Active",
                     ach_company_id=body.company_id_ach.upper(), ach_from=body.date_from, ach_to=body.date_to, expires_at=body.date_to, fee=fee, created_by=ctx.user_id)
    db.add(sp)
    await db.flush()
    await core_banking.post(db, account_id=a.id, dc="D", amount=fee, rail="fee", bai_code="481", description=f"ACH STOP FEE {sp.ach_company_id}", category="Bank fee", customer_ref=sp.id[:8])
    await audit(db, ctx, "stop_payment.ach", "stop_payment", sp.id, after=body.model_dump())
    return to_dict(sp)


@router.get("/stop-payments/manage")
async def manage(account_id: str | None = None, status: str | None = None, host_status: str | None = None, check_number: str | None = None, placed_from: str | None = None,
                 placed_to: str | None = None, expiring_days: int | None = None, kind: str | None = None, ctx: Ctx = Depends(require("stop.view")),
                 db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-02: filters by account, status, check number, date placed and an expiry window ('expiring in 30 days')."""
    q = select(StopPayment, Account.nickname, Account.account_number_last4).join(Account, Account.id == StopPayment.account_id).where(StopPayment.company_id.in_(ctx.company_ids))
    if account_id:
        q = q.where(StopPayment.account_id == account_id)
    if status:
        q = q.where(StopPayment.status == status)
    if host_status:
        q = q.where(StopPayment.host_status == host_status)
    if kind:
        q = q.where(StopPayment.kind == kind)
    if check_number:
        q = q.where(StopPayment.check_from <= check_number, func.coalesce(StopPayment.check_to, StopPayment.check_from) >= check_number)
    if placed_from:
        q = q.where(func.substr(StopPayment.created_at, 1, 10) >= placed_from)
    if placed_to:
        q = q.where(func.substr(StopPayment.created_at, 1, 10) <= placed_to)
    if expiring_days is not None:
        q = q.where(StopPayment.status == "active", StopPayment.expires_at <= (clock.today() + timedelta(days=expiring_days)).isoformat())
    rows = (await db.execute(q.order_by(StopPayment.expires_at))).all()
    return {"items": [{**to_dict(r), "account": n or f"••••{l4}"} for r, n, l4 in rows], "total": len(rows)}


class RenewIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)
    duration_months: int = 6


@router.post("/stop-payments/renew")
async def renew(body: RenewIn, ctx: Ctx = Depends(require("stop.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Bulk renew: extends from the later of today and the current expiry, and charges the fee again."""
    if body.duration_months not in (6, 12):
        raise AppError("VALIDATION_ERROR", "Duration must be 6 or 12 months.")
    fee = await _stop_fee(db, ctx)
    done, skipped = [], []
    for sid in body.ids:
        sp = await get_scoped(db, ctx, StopPayment, sid)
        ctx.need("stop.initiate", sp.account_id)
        if sp.status != "active" or sp.kind == "ach":
            skipped.append({"id": sid, "reason": "Only active check stops can be renewed."})
            continue
        sp.expires_at = _expiry(body.duration_months, sp.expires_at)
        await core_banking.post(db, account_id=sp.account_id, dc="D", amount=fee, rail="fee", bai_code="481", description=f"STOP RENEWAL FEE #{sp.check_from}", category="Bank fee", customer_ref=sp.id[:8])
        done.append(sid)
    await audit(db, ctx, "stop_payment.renewed", "stop_payment", None, after={"count": len(done)})
    return {"renewed": done, "skipped": skipped}


@router.post("/stop-payments/{sid}/release")
async def release(sid: str, ctx: Ctx = Depends(require("stop.cancel")), db: AsyncSession = Depends(get_db, scope="function")):
    sp = await get_scoped(db, ctx, StopPayment, sid)
    ctx.need("stop.cancel", sp.account_id)
    if sp.status != "active":
        raise AppError("INVALID_TRANSITION", "This stop is not active.")
    sp.status, sp.host_status = "cancelled", "Released"
    await audit(db, ctx, "stop_payment.released", "stop_payment", sp.id)
    return to_dict(sp)
