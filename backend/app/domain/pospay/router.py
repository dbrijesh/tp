"""Positive pay and check services endpoints (SPEC 9.1 POSPAY, CHECKS)."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import registries as R
from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import conv, to_dict
from app.core.types import utcnow, uuid7
from app.domain.accounts import service as asvc
from app.domain.pospay import service as svc
from app.domain.transactions import service as tsvc
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.identity import LegalEntity, User
from app.models.ops import AchFilterRule, CheckIssue, PPException, PresentedItem, StopPayment
from app.models.payments import FeeSchedule, ImportProfile
from app.simulators import core_banking
from app.simulators.images import check_png

router = APIRouter(tags=["pospay"])


async def _acct(db: AsyncSession, ctx: Ctx, account_id: str, perm: str) -> Account:
    a = await db.get(Account, account_id)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Account not found.")
    ctx.need(perm, a.id)
    return a


# =============================================================== overview ===========================================================
@router.get("/pospay/overview")
async def overview(ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Fraud & Positive Pay landing data: open exceptions, cut-off, enrolled accounts."""
    from app.core.calendars import calendars

    today = clock.today().isoformat()
    open_ = (await db.execute(select(PPException.kind, func.count(), func.sum(PPException.amount)).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open").group_by(PPException.kind))).all()
    enrolled = await db.scalar(select(func.count()).select_from(Account).where(Account.company_id.in_(ctx.company_ids), Account.services_json.like('%"positive_pay"%'), Account.status == "open"))
    total = await db.scalar(select(func.count()).select_from(Account).where(Account.company_id.in_(ctx.company_ids), Account.account_type.in_(("demand_deposit", "structured")), Account.status == "open"))
    decided = (await db.execute(select(PPException.status, func.count()).where(PPException.company_id.in_(ctx.company_ids), PPException.exception_date == today).group_by(PPException.status))).all()
    return {"open": {k: {"count": n, "amount": str(a)} for k, n, a in open_}, "cutoff": calendars.cutoff_status("positive_pay_decision"), "enrolled_accounts": enrolled or 0, "eligible_accounts": total or 0,
            "decided_today": dict(decided), "default_decision": ctx.setting("default_pospay_decision", "return")}


# =============================================================== check issues (PP-01) ================================================
class IssueIn(BaseModel):
    account_id: str
    check_number: str = Field(min_length=1, max_length=12, pattern=r"^\d+$")
    amount: str
    issue_date: date
    payee_name: str | None = None


@router.get("/check-issues")
async def list_issues(account_id: str | None = None, status: str | None = None, check_from: str | None = None, check_to: str | None = None, date_from: str | None = None, date_to: str | None = None,
                      q: str | None = None, limit: int = Query(200, le=1000), offset: int = 0, ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(CheckIssue).where(CheckIssue.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(CheckIssue.account_id == account_id)
    if status:
        stmt = stmt.where(CheckIssue.status == status)
    if check_from:
        stmt = stmt.where(func.cast(CheckIssue.check_number, __import__("sqlalchemy").Integer) >= int(check_from))
    if check_to:
        stmt = stmt.where(func.cast(CheckIssue.check_number, __import__("sqlalchemy").Integer) <= int(check_to))
    if date_from:
        stmt = stmt.where(CheckIssue.issue_date >= date_from)
    if date_to:
        stmt = stmt.where(CheckIssue.issue_date <= date_to)
    if q:
        stmt = stmt.where(or_(CheckIssue.payee_name.ilike(f"%{q}%"), CheckIssue.check_number == q))
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(CheckIssue.issue_date.desc(), CheckIssue.check_number.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "items": [to_dict(r) for r in rows]}


@router.post("/check-issues")
async def create_issues(body: list[IssueIn], ctx: Ctx = Depends(require("pospay.issue")), db: AsyncSession = Depends(get_db, scope="function")):
    """Manual issue entry (single or several)."""
    out, errors = [], []
    for i, b in enumerate(body, start=1):
        try:
            a = await _acct(db, ctx, b.account_id, "pospay.issue")
            amt = Decimal(b.amount)
            if amt <= 0:
                raise AppError("VALIDATION_ERROR", "Amount must be greater than zero.")
            dup = await db.scalar(select(CheckIssue.id).where(CheckIssue.account_id == a.id, CheckIssue.check_number == b.check_number, CheckIssue.void.is_(False)))
            if dup:
                raise AppError("CONFLICT", f"Check {b.check_number} is already on the issue register for this account.")
            c = CheckIssue(id=uuid7(), company_id=a.company_id, account_id=a.id, check_number=b.check_number, amount=amt, issue_date=b.issue_date.isoformat(), payee_name=b.payee_name, source="manual", created_by=ctx.user_id)
            db.add(c)
            out.append(c.id)
        except (AppError, ValueError) as e:
            errors.append({"row": i, "message": getattr(e, "message", str(e))})
    await audit(db, ctx, "pospay.issues_added", "check_issue", None, after={"count": len(out)})
    return {"created": len(out), "errors": errors}


CSV_FIELDS = {"account": ["account", "account number", "account_number", "acct"], "check_number": ["check number", "check_number", "check", "serial", "check no"],
              "amount": ["amount", "amt"], "issue_date": ["issue date", "issue_date", "date"], "payee_name": ["payee", "payee name", "payee_name"], "void": ["void", "voided"]}


@router.post("/check-issues/upload")
async def upload_issues(file: UploadFile = File(...), account_id: str | None = Form(None), profile_id: str | None = Form(None), ctx: Ctx = Depends(require("pospay.issue")),
                        db: AsyncSession = Depends(get_db, scope="function")):
    """Issue file upload (CSV with a mapping profile, or fixed width via profile layout)."""
    import json

    text = (await file.read()).decode("utf-8-sig", errors="replace")
    prof = await db.get(ImportProfile, profile_id) if profile_id else None
    rows: list[dict] = []
    if prof and prof.mapping_json.get("fixed"):
        lay = prof.mapping_json["fixed"]
        for line in text.splitlines():
            if line.strip():
                rows.append({k: line[a:b].strip() for k, (a, b) in lay.items()})
    else:
        rd = csv.DictReader(io.StringIO(text))
        mp = (prof.mapping_json if prof else None) or {}
        for r in rd:
            n = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            row = {}
            for f, names in CSV_FIELDS.items():
                col = mp.get(f)
                row[f] = n.get(col.lower()) if col else next((n[x] for x in names if x in n), None)
            rows.append(row)
    accts = {a.account_number_last4: a for a in (await db.scalars(select(Account).where(Account.company_id.in_(ctx.company_ids)))).all()}
    fixed = await db.get(Account, account_id) if account_id else None
    created, errors = 0, []
    for i, r in enumerate(rows, start=2):
        try:
            a = fixed or accts.get((r.get("account") or "")[-4:])
            if a is None:
                raise ValueError("Account not found (give an account on the row or choose one for the file).")
            ctx.need("pospay.issue", a.id)
            if not (r.get("check_number") or "").isdigit():
                raise ValueError("Check number must be digits.")
            amt = Decimal((r.get("amount") or "x").replace(",", ""))
            d = date.fromisoformat(r["issue_date"])
            ex = await db.scalar(select(CheckIssue).where(CheckIssue.account_id == a.id, CheckIssue.check_number == r["check_number"]))
            void = (r.get("void") or "").strip().lower() in ("y", "yes", "true", "1", "v")
            if ex:
                if void:
                    ex.void, ex.status = True, "void"
                    created += 1
                    continue
                raise ValueError(f"Check {r['check_number']} is already registered.")
            db.add(CheckIssue(id=uuid7(), company_id=a.company_id, account_id=a.id, check_number=r["check_number"], amount=amt, issue_date=d.isoformat(), payee_name=r.get("payee_name"),
                              void=void, status="void" if void else "outstanding", source="file", created_by=ctx.user_id))
            created += 1
        except (ValueError, KeyError, AppError, InvalidOperation) as e:
            errors.append({"row": i, "message": ("Amount is not a number." if isinstance(e, InvalidOperation) else str(getattr(e, "message", e)))})
    await audit(db, ctx, "pospay.issue_file", "check_issue", None, after={"file": file.filename, "created": created, "errors": len(errors)})
    return {"created": created, "errors": errors, "total_rows": len(rows)}


@router.post("/check-issues/{iid}/void")
async def void_issue(iid: str, ctx: Ctx = Depends(require("pospay.issue")), db: AsyncSession = Depends(get_db, scope="function")):
    """PP-09: void an issued check."""
    i = await get_scoped(db, ctx, CheckIssue, iid)
    if i.status == "paid":
        raise AppError("INVALID_TRANSITION", "A paid check cannot be voided.")
    i.void, i.status = True, "void"
    await audit(db, ctx, "pospay.check_voided", "check_issue", i.id, after={"check": i.check_number})
    return to_dict(i)


# =============================================================== exceptions (PP-04) =================================================
@router.get("/pp-exceptions")
async def list_exceptions(status: str | None = "open", kind: str | None = None, review: bool | None = None, account_id: str | None = None, date_from: str | None = None, date_to: str | None = None, due_today: bool = False,
                          limit: int = Query(200, le=1000), offset: int = 0, ctx: Ctx = Depends(require(any_of=["pospay.view", "achfilter.view"])), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(PPException, Account.nickname, Account.account_number_last4).join(Account, Account.id == PPException.account_id).where(PPException.company_id.in_(ctx.company_ids))
    allowed = ents.allowed_accounts(ctx.ent, "pospay.decision")
    if allowed is not None:
        stmt = stmt.where(PPException.account_id.in_(allowed))
    if status and status != "all":
        stmt = stmt.where(PPException.status == status)
    if kind:
        stmt = stmt.where(PPException.kind == kind)
    if review is True:
        stmt = stmt.where(__import__("app.fileops.pospay25", fromlist=["x"]).review_only())
    elif review is False:
        stmt = stmt.where(~__import__("app.fileops.pospay25", fromlist=["x"]).review_only())
    if account_id:
        stmt = stmt.where(PPException.account_id == account_id)
    if date_from:
        stmt = stmt.where(PPException.exception_date >= date_from)
    if date_to:
        stmt = stmt.where(PPException.exception_date <= date_to)
    if due_today:
        stmt = stmt.where(PPException.exception_date == clock.today().isoformat())
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.execute(stmt.order_by(PPException.decision_cutoff_at, PPException.created_at).limit(limit).offset(offset))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    now = clock.now()
    return {"total": total, "cutoff_state": __import__("app.core.calendars", fromlist=["calendars"]).calendars.cutoff_status("positive_pay_decision"), "items": [
        {**to_dict(e, exclude={"ach_entry_ref"}), "account": nick or f"••••{l4}", "decision_by_name": names.get(e.decision_by), "reasons": [{"code": c, "text": svc.REASON_TEXT.get(c, c)} for c in e.reason_codes],
         "minutes_to_cutoff": int((e.decision_cutoff_at - now).total_seconds() // 60) if e.decision_cutoff_at and e.status == "open" else None, "has_image": e.kind == "check"} for e, nick, l4 in rows]}


@router.get("/pp-exceptions/{eid}/images")
async def exception_image(eid: str, side: str = Query("front", pattern="^(front|back)$"), ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    e = await get_scoped(db, ctx, PPException, eid)
    if e.kind != "check":
        raise AppError("NOT_FOUND", "ACH exceptions have no image.")
    a = await db.get(Account, e.account_id)
    le = await db.get(LegalEntity, a.legal_entity_id)
    png = check_png(side, e.check_number or "0", format(e.amount, "f"), e.payee_name or "", le.name if le else "", e.exception_date, a.routing_number or "021000021", a.account_number_last4.zfill(10), "", "check")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})


class DecisionItem(BaseModel):
    id: str
    decision: str = Field(pattern="^(pay|return)$")
    reason: str | None = None


class DecideIn(BaseModel):
    items: list[DecisionItem] = Field(min_length=1, max_length=500)


@router.post("/pp-exceptions/decide")
async def decide_exceptions(body: DecideIn, request: Request, ctx: Ctx = Depends(require(any_of=["pospay.decision", "achfilter.decision"])), db: AsyncSession = Depends(get_db, scope="function")):
    """Bulk decision: pay or return, with a return reason. After the cut-off the default applies (PP-04)."""
    done, failed = [], []
    for it in body.items:
        try:
            async with db.begin_nested():
                e = await get_scoped(db, ctx, PPException, it.id)
                ctx.need("pospay.decision" if e.kind == "check" else "achfilter.decision", e.account_id)
                e = await svc.decide(db, ctx, e, it.decision, it.reason)
                done.append({"id": e.id, "status": e.status, "pending_approval": e.pending_approval})
        except AppError as ex:
            failed.append({"id": it.id, "code": ex.code, "message": ex.message})
    return {"done": done, "failed": failed}


@router.get("/pp-return-reasons")
async def return_reasons(ctx: Ctx = Depends(require("pospay.view"))):
    return {"check": ["Refer to maker", "Stale dated", "Duplicate presentment", "Amount does not match", "Payee does not match", "Not authorised", "Stop payment", "Other"],
            "ach": [{"code": "R29", "text": "Corporate customer advises not authorised"}, {"code": "R10", "text": "Customer advises not authorised"}, {"code": "R07", "text": "Authorisation revoked"},
                    {"code": "R08", "text": "Payment stopped"}]}


# =============================================================== ACH filters (PP-06) ================================================
class AchRuleIn(BaseModel):
    account_id: str
    mode: str = Field(pattern="^(block_all|allow_all|allow_listed)$")
    direction: str = Field(default="debit", pattern="^(debit|credit)$")
    originator_company_id: str | None = None
    originator_name: str | None = None
    max_amount: str | None = None
    sec_codes: list[str] = []
    expires_at: date | None = None


@router.get("/ach-filters")
async def list_filters(account_id: str | None = None, ctx: Ctx = Depends(require("achfilter.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(AchFilterRule, Account.nickname, Account.account_number_last4).join(Account, Account.id == AchFilterRule.account_id).where(AchFilterRule.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(AchFilterRule.account_id == account_id)
    rows = (await db.execute(stmt.order_by(Account.nickname))).all()
    return {"items": [{**to_dict(r), "account": nick or f"••••{l4}"} for r, nick, l4 in rows]}


@router.post("/ach-filters")
async def create_filter(body: AchRuleIn, ctx: Ctx = Depends(require("achfilter.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await _acct(db, ctx, body.account_id, "achfilter.edit")
    if body.mode == "allow_listed" and not body.originator_company_id:
        raise AppError("VALIDATION_ERROR", "Enter the originator's ACH company ID for an authorised originator.")
    for sc in body.sec_codes:
        if sc not in [x[0] for x in R.SEC_CODES]:
            raise AppError("VALIDATION_ERROR", f"{sc} is not a valid SEC code.")
    r = AchFilterRule(id=uuid7(), company_id=a.company_id, account_id=a.id, mode=body.mode, direction=body.direction, originator_company_id=body.originator_company_id, originator_name=body.originator_name,
                      max_amount=Decimal(body.max_amount) if body.max_amount else None, sec_codes=body.sec_codes, expires_at=body.expires_at.isoformat() if body.expires_at else None, created_by=ctx.user_id)
    db.add(r)
    sv = list(a.services_json or [])
    if "ach_filter" not in sv:
        a.services_json = [*sv, "ach_filter"]
    await audit(db, ctx, "achfilter.created", "ach_filter_rule", r.id, after=body.model_dump(mode="json"))
    return to_dict(r)


@router.delete("/ach-filters/{rid}")
async def delete_filter(rid: str, ctx: Ctx = Depends(require("achfilter.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, AchFilterRule, rid)
    await db.delete(r)
    await audit(db, ctx, "achfilter.deleted", "ach_filter_rule", rid)
    return {"ok": True}


# =============================================================== reports (PP-08) ====================================================
@router.get("/pp-reports/{rtype}")
async def pp_report(rtype: str, account_id: str | None = None, date_from: str | None = None, date_to: str | None = None, limit: int = Query(2000, le=20000),
                    ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Issued-item register, outstanding checks, paid checks, stale checks, exception decisions with who and when."""
    if rtype in ("issued", "outstanding", "paid", "stale"):
        stmt = select(CheckIssue, Account.nickname).join(Account, Account.id == CheckIssue.account_id).where(CheckIssue.company_id.in_(ctx.company_ids))
        if rtype == "outstanding":
            stmt = stmt.where(CheckIssue.status == "outstanding")
        elif rtype == "paid":
            stmt = stmt.where(CheckIssue.status == "paid")
        elif rtype == "stale":
            stmt = stmt.where(CheckIssue.stale.is_(True))
        if account_id:
            stmt = stmt.where(CheckIssue.account_id == account_id)
        if date_from:
            stmt = stmt.where(CheckIssue.issue_date >= date_from)
        if date_to:
            stmt = stmt.where(CheckIssue.issue_date <= date_to)
        rows = (await db.execute(stmt.order_by(CheckIssue.issue_date.desc()).limit(limit))).all()
        items = [{"account": n, "check_number": i.check_number, "amount": format(i.amount, "f"), "issue_date": i.issue_date, "payee": i.payee_name, "status": i.status, "paid_date": i.paid_date,
                  "source": i.source} for i, n in rows]
        return {"report": rtype, "columns": ["account", "check_number", "amount", "issue_date", "payee", "status", "paid_date", "source"], "items": items,
                "totals": {"count": len(items), "amount": format(sum((Decimal(x["amount"]) for x in items), Decimal(0)), "f")}}
    if rtype == "decisions":
        stmt = select(PPException, Account.nickname).join(Account, Account.id == PPException.account_id).where(PPException.company_id.in_(ctx.company_ids), PPException.status != "open")
        if account_id:
            stmt = stmt.where(PPException.account_id == account_id)
        if date_from:
            stmt = stmt.where(PPException.exception_date >= date_from)
        if date_to:
            stmt = stmt.where(PPException.exception_date <= date_to)
        rows = (await db.execute(stmt.order_by(PPException.decision_at.desc()).limit(limit))).all()
        names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
        items = [{"account": n, "kind": e.kind, "check_number": e.check_number, "originator": e.originator_name, "amount": format(e.amount, "f"), "reasons": ", ".join(e.reason_codes), "decision": e.status,
                  "decided_by": names.get(e.decision_by) or ("System (default at cut-off)" if e.status == "defaulted" else None), "decided_at": e.decision_at.isoformat() if e.decision_at else None,
                  "return_reason": e.return_reason, "date": e.exception_date} for e, n in rows]
        return {"report": rtype, "columns": ["date", "account", "kind", "check_number", "originator", "amount", "reasons", "decision", "decided_by", "decided_at", "return_reason"], "items": items,
                "totals": {"count": len(items)}}
    raise AppError("NOT_FOUND", "Unknown report.")


# =============================================================== stop payments (CHK-01) ============================================
class StopIn(BaseModel):
    account_id: str
    check_from: str = Field(pattern=r"^\d{1,12}$")
    check_to: str | None = Field(default=None, pattern=r"^\d{1,12}$")
    amount: str | None = None
    reason: str = Field(min_length=3, max_length=120)
    duration_months: int = Field(default=6, ge=6, le=12)
    auto_renew: bool = False


async def _stop_fee(db: AsyncSession, ctx: Ctx) -> Decimal:
    from app.models.identity import Company

    c = await db.get(Company, ctx.company_id)
    row = await db.scalar(select(FeeSchedule).where(FeeSchedule.tier == (c.tier if c else "standard"), FeeSchedule.rail == "stop_payment"))
    return row.fee if row else Decimal("25")


@router.get("/stop-payments/fee")
async def stop_fee(ctx: Ctx = Depends(require("stop.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"fee": format(await _stop_fee(db, ctx), "f"), "currency": "USD"}


@router.get("/stop-payments")
async def list_stops(account_id: str | None = None, status: str | None = None, ctx: Ctx = Depends(require("stop.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(StopPayment, Account.nickname, Account.account_number_last4).join(Account, Account.id == StopPayment.account_id).where(StopPayment.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(StopPayment.account_id == account_id)
    if status:
        stmt = stmt.where(StopPayment.status == status)
    rows = (await db.execute(stmt.order_by(StopPayment.created_at.desc()))).all()
    return {"items": [{**to_dict(r), "account": n or f"••••{l4}"} for r, n, l4 in rows]}


@router.post("/stop-payments")
async def place_stop(body: StopIn, request: Request, ctx: Ctx = Depends(require("stop.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Single check or range, optional amount, reason, 6 or 12 months, auto-renew; fee shown and posted (CHK-01)."""
    a = await _acct(db, ctx, body.account_id, "stop.initiate")
    if a.account_type not in ("demand_deposit", "structured"):
        raise AppError("VALIDATION_ERROR", "Stop payments can only be placed on checking accounts.")
    if body.check_to and int(body.check_to) < int(body.check_from):
        raise AppError("VALIDATION_ERROR", "The last check number must be at least the first.")
    if body.duration_months not in (6, 12):
        raise AppError("VALIDATION_ERROR", "Duration must be 6 or 12 months.")
    fee = await _stop_fee(db, ctx)
    sp = StopPayment(id=uuid7(), company_id=a.company_id, account_id=a.id, check_from=body.check_from, check_to=body.check_to, amount=Decimal(body.amount) if body.amount else None, reason=body.reason,
                     duration_months=body.duration_months, auto_renew=body.auto_renew, expires_at=(clock.today() + timedelta(days=30 * body.duration_months)).isoformat(), fee=fee, created_by=ctx.user_id)
    db.add(sp)
    await db.flush()
    paid = await db.scalar(select(func.count()).select_from(CheckIssue).where(CheckIssue.account_id == a.id, CheckIssue.status == "paid", CheckIssue.check_number >= body.check_from,
                                                                              CheckIssue.check_number <= (body.check_to or body.check_from)))
    await core_banking.post(db, account_id=a.id, dc="D", amount=fee, rail="fee", bai_code="481", description=f"STOP PAYMENT FEE #{body.check_from}", category="Bank fee", customer_ref=sp.id[:8])
    await audit(db, ctx, "stop_payment.placed", "stop_payment", sp.id, after=body.model_dump())
    return {**to_dict(sp), "warning": f"{paid} check(s) in this range have already been paid." if paid else None}


@router.post("/stop-payments/{sid}/cancel")
async def cancel_stop(sid: str, ctx: Ctx = Depends(require("stop.cancel")), db: AsyncSession = Depends(get_db, scope="function")):
    sp = await get_scoped(db, ctx, StopPayment, sid)
    ctx.need("stop.cancel", sp.account_id)
    if sp.status != "active":
        raise AppError("INVALID_TRANSITION", "This stop payment is not active.")
    sp.status = "cancelled"
    await audit(db, ctx, "stop_payment.cancelled", "stop_payment", sp.id)
    return to_dict(sp)


# =============================================================== check inquiry & CDA (CHK-02, CHK-04, CHK-05) ======================
class CheckSearch(BaseModel):
    account_ids: list[str] = []
    check_number: str | None = None
    check_from: str | None = None
    check_to: str | None = None
    amount_min: str | None = None
    amount_max: str | None = None
    date: dict | None = None
    cursor: str | None = None
    limit: int = 100


@router.post("/checks/search")
async def check_search(body: CheckSearch, ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """CHK-02: search paid checks by number/range/amount/date; images via /transactions/{id}/images."""
    f: dict = {"rails": ["check_paid"], "has_image": True}
    for k in ("account_ids", "check_number", "check_from", "check_to", "amount_min", "amount_max", "date"):
        v = getattr(body, k)
        if v:
            f[k] = v
    return await tsvc.search(db, ctx, {"filters": f, "limit": body.limit, "cursor": body.cursor, "with_total": True})


@router.get("/cda/presentment")
async def cda_presentment(ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """CHK-04: first and second presentment, funding requirement, early-morning notification."""
    res = await asvc.search(db, ctx, {"filters": {"account_subtypes": ["cda"], "statuses": ["open"]}, "limit": 200,
                                       "balance_columns": ["current_available", "cda_first_presentment", "cda_second_presentment", "cda_total_presentment", "cda_funding_requirement"]})
    today = clock.today().isoformat()
    items = []
    for it in res["items"]:
        pres = (await db.scalars(select(PresentedItem).where(PresentedItem.account_id == it["id"], PresentedItem.presented_date == today).order_by(PresentedItem.presentment, PresentedItem.created_at))).all()
        items.append({**it, "presented": [{"check_number": p.check_number, "amount": format(p.amount, "f"), "presentment": p.presentment, "status": p.match_status} for p in pres[:50]],
                      "early_morning_notification": {"sent": True, "at": f"{today}T07:00:00-04:00", "message": f"First presentment {it['balances']['cda_first_presentment']} - funding requirement {it['balances']['cda_funding_requirement']}"}})
    return {"items": items, "business_date": today}


class FundIn(BaseModel):
    cda_account_id: str
    from_account_id: str


@router.post("/cda/fund")
async def cda_fund(body: FundIn, ctx: Ctx = Depends(require("transfers.internal.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """CDA funding transfer shortcut: creates a draft transfer for exactly the funding requirement; the user reviews and submits."""
    from app.domain.payments import service as pay

    bal = await db.get(AccountBalance, body.cda_account_id)
    a = await _acct(db, ctx, body.cda_account_id, "accounts.view")
    if bal is None or bal.cda_funding_requirement <= 0:
        raise AppError("VALIDATION_ERROR", "This account has no funding requirement right now.")
    p, warns = await pay.create(db, ctx, {"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": body.from_account_id,
                                          "credit_account_id": a.id, "amount": str(bal.cda_funding_requirement), "remittance_text": "CDA funding"})
    return {"payment_id": p.id, "reference": p.reference, "amount": format(p.amount, "f"), "warnings": warns}


@router.get("/deposits/returned")
async def returned_deposits(date_from: str | None = None, ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """CHK-05: deposit corrections and returned deposited items, with images."""
    f: dict = {"bai_codes": ["502", "506", "210"], "date": {"preset": "last_90_days"}} if not date_from else {"bai_codes": ["502", "506", "210"], "date": {"from": date_from}}
    return await tsvc.search(db, ctx, {"filters": f, "limit": 200, "with_total": True})


# =============================================================== teller-line positive pay (PP-05) ===================================
class TellerIn(BaseModel):
    account_number_last4: str
    check_number: str
    amount: str
    payee_name: str | None = None
    company: str | None = None


@router.post("/pospay/teller-verify")
async def teller_verify(body: TellerIn, ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated real-time teller API: branch encashment verified against issues. Bank tellers call this; clients can use it to test their issue files."""
    a = await db.scalar(select(Account).where(Account.company_id.in_(ctx.company_ids), Account.account_number_last4 == body.account_number_last4))
    if a is None:
        raise AppError("NOT_FOUND", "Account not found.")
    issue, reasons = await svc.match(db, a, body.check_number, Decimal(body.amount), body.payee_name)
    sp = await svc.stop_hit(db, a.id, body.check_number, Decimal(body.amount))
    if sp:
        reasons = ["STOP_PAYMENT", *reasons]
    return {"verdict": "pay" if not reasons else "refer", "reasons": [{"code": r, "text": svc.REASON_TEXT.get(r, "A stop payment is on file." if r == "STOP_PAYMENT" else r)} for r in reasons], "issue": to_dict(issue) if issue else None}


_ = (security, utcnow, Transaction)
