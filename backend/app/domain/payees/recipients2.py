"""Recipient account status, prenote, and bulk management (SPEC_ENHANCEMENTS NOTE-18, NOTE-32, NOTE-33). Prenotes are zero-dollar ACH entries; the account becomes Active on its own
once the waiting period (default 3 banking days) has passed with no return. A return moves it to Prenote failed with the return code."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.models.payments import Payee, PayeeAccount, Payment

router = APIRouter(tags=["recipients"])
CAL = "USD-FED"
DEFAULT_WAIT = 3  # banking days; SPEC_ENHANCEMENTS 15: confirm against current Nacha rules


def wait_days(settings: dict) -> int:
    try:
        return max(int((settings or {}).get("prenote_wait_days", DEFAULT_WAIT)), 0)
    except (TypeError, ValueError):
        return DEFAULT_WAIT


async def _account(db: AsyncSession, ctx: Ctx, aid: str) -> tuple[Payee, PayeeAccount]:
    a = await db.get(PayeeAccount, aid)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Recipient account not found.")
    return await db.get(Payee, a.payee_id), a


class StatusIn(BaseModel):
    status: str = Field(pattern="^(active|hold)$")


@router.post("/payee-accounts/{aid}/status")
async def set_status(aid: str, body: StatusIn, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Active or Hold. Prenote states are set by the prenote itself, so a user cannot skip the waiting period by setting Active."""
    payee, a = await _account(db, ctx, aid)
    if a.status in ("prenote", "prenote_failed") and body.status == "active":
        raise AppError("VALIDATION_ERROR", "This account is in the prenote process. It becomes active on its own when the prenote matures.")
    before = a.status
    a.status = body.status
    await audit(db, ctx, "payee_account.status", "payee_account", a.id, before={"status": before}, after={"status": a.status})
    return {"id": a.id, "status": a.status}


@router.post("/payee-accounts/{aid}/prenote")
async def send_prenote(aid: str, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-32: records a zero-dollar prenote for the next ACH window and puts the account in Prenote. The ACH batch picks up the prenote payment."""
    from app.domain.payments import service as pay

    payee, a = await _account(db, ctx, aid)
    if "ach_credit" not in (a.rail_set or []) and "ach_debit" not in (a.rail_set or []):
        raise AppError("VALIDATION_ERROR", "Only ACH accounts can be sent a prenote.")
    if a.status == "prenote":
        raise AppError("CONFLICT", "A prenote is already on its way for this account.")
    debit = await _funding_account(db, ctx)
    sec = a.default_sec or ("CCD" if payee.type == "business" else "PPD")
    sub = {"CCD": "ccd", "PPD": "ppd", "CTX": "ctx"}.get(sec, "ccd")
    p, _ = await pay.create(db, ctx, {"rail": "ach_credit", "payment_type": "prenote", "payment_subtype": sub, "debit_account_id": debit, "payee_id": payee.id, "payee_account_id": a.id,
                                      "amount": "0", "currency": "USD", "is_prenote": True})
    start = clock.today()
    a.status, a.prenote_payment_id, a.prenote_sent_on = "prenote", p.id, start.isoformat()
    a.prenote_matures_on = calendars.next_business_day(CAL, start, wait_days(ctx.settings)).isoformat()
    a.prenote_return_code = None
    await audit(db, ctx, "payee_account.prenote", "payee_account", a.id, after={"payment": p.id, "matures": a.prenote_matures_on})
    return {"id": a.id, "status": a.status, "payment_id": p.id, "matures_on": a.prenote_matures_on}


async def _funding_account(db: AsyncSession, ctx: Ctx) -> str:
    from app.models.accounts import Account

    acct = await db.scalar(select(Account.id).where(Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD").limit(1))
    if acct is None:
        raise AppError("VALIDATION_ERROR", "There is no open USD account to send the prenote from.")
    return acct


async def mature_prenotes(s: AsyncSession) -> int:
    """BJ-20: move accounts to Active when the waiting period is over and no return came back."""
    today = clock.today().isoformat()
    n = 0
    for a in (await s.scalars(select(PayeeAccount).where(PayeeAccount.status == "prenote", PayeeAccount.prenote_matures_on <= today))).all():
        a.status = "active"
        n += 1
    return n


async def prenote_returned(s: AsyncSession, payment: Payment, code: str) -> bool:
    """Called when a return arrives for a prenote payment (FI-034)."""
    if not payment.is_prenote or not payment.payee_account_id:
        return False
    a = await s.get(PayeeAccount, payment.payee_account_id)
    if a is None:
        return False
    a.status, a.prenote_return_code = "prenote_failed", code
    return True


class BulkIn(BaseModel):
    action: str = Field(pattern="^(hold|activate|prenote|tag|delete)$")
    account_ids: list[str] = Field(default_factory=list, max_length=500)
    payee_ids: list[str] = Field(default_factory=list, max_length=500)
    tag: str | None = Field(default=None, max_length=30)


@router.post("/recipients/bulk")
async def bulk(body: BulkIn, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-33: hold, activate, prenote, tag (by recipient) or delete in one request. Each item is handled on its own and failures are listed."""
    done, failed = [], []
    if body.action in ("hold", "activate", "prenote"):
        for aid in body.account_ids:
            try:
                if body.action == "prenote":
                    r = await send_prenote(aid, ctx, db)
                else:
                    r = await set_status(aid, StatusIn(status="hold" if body.action == "hold" else "active"), ctx, db)
                done.append(r["id"])
            except AppError as e:
                failed.append({"id": aid, "reason": e.message})
    else:
        for pid in body.payee_ids:
            p = await db.get(Payee, pid)
            if p is None or p.company_id not in ctx.company_ids:
                failed.append({"id": pid, "reason": "Recipient not found."})
            elif body.action == "tag":
                if not body.tag:
                    failed.append({"id": pid, "reason": "Enter a tag."})
                else:
                    p.tags_json = sorted({*(p.tags_json or []), body.tag})
                    done.append(pid)
            else:
                open_pay = await db.scalar(select(func.count()).select_from(Payment).where(Payment.payee_id == p.id, Payment.status.in_(("PENDING_APPROVAL", "APPROVED", "SCHEDULED", "PENDING_RELEASE"))))
                if open_pay:
                    failed.append({"id": pid, "reason": f"{open_pay} payment(s) are still in progress."})
                else:
                    p.status = "deleted"
                    done.append(pid)
    await audit(db, ctx, f"recipients.bulk_{body.action}", "payee", None, after={"done": len(done), "failed": len(failed)})
    return {"done": done, "failed": failed}


@router.get("/recipients/accounts")
async def accounts(status: str | None = None, sec: str | None = None, tag: str | None = None, has_hold: bool | None = None, limit: int = Query(200, le=1000),
                   ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Recipient accounts with their status for the manage screen (NOTE-33 filters)."""
    q = select(PayeeAccount, Payee).join(Payee, Payee.id == PayeeAccount.payee_id).where(PayeeAccount.company_id.in_(ctx.company_ids), Payee.status != "deleted")
    if status:
        q = q.where(PayeeAccount.status == status)
    if has_hold:
        q = q.where(PayeeAccount.status == "hold")
    rows = (await db.execute(q.order_by(Payee.name).limit(limit))).all()
    out = []
    for a, p in rows:
        if tag and tag not in (p.tags_json or []):
            continue
        if sec and sec not in (a.sec_codes_json or []):
            continue
        out.append({"account_id": a.id, "payee_id": p.id, "payee": p.name, "last4": a.last4, "bank": a.bank_name, "status": a.status, "matures_on": a.prenote_matures_on,
                    "return_code": a.prenote_return_code, "tags": p.tags_json or [], "rails": a.rail_set})
    return {"items": out, "total": len(out)}


_ = (timedelta, to_dict)
