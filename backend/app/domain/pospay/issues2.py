"""Issue maintenance and the single Fraud Center (SPEC_ENHANCEMENTS NOTE-14, NOTE-15) with ARPS issue flows (NOTE-12: FI-071/072 out, FI-073 corrections, FI-074 ack)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.models.accounts import Account
from app.models.ops import CheckIssue, PPException, PresentedItem

router = APIRouter(tags=["issues"])
MAX_ROWS = 1000


class IssueRow(BaseModel):
    account_id: str
    check_number: str
    amount: str | None = None
    issue_date: str | None = None
    payee_name: str | None = Field(default=None, max_length=120)
    additional_payees: list[str] = Field(default_factory=list, max_length=4)
    void: bool = False


class BulkIssues(BaseModel):
    rows: list[IssueRow] = Field(min_length=1, max_length=MAX_ROWS)


@router.post("/check-issues/bulk")
async def bulk_issues(body: BulkIssues, ctx: Ctx = Depends(require("pospay.issue")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-15: add, edit and void many checks at once. Each row stands alone. A change to a check already sent to ARPS becomes a correction record (FI-073)."""
    results, counts = [], {"added": 0, "edited": 0, "voided": 0, "corrections": 0}
    seen: set[tuple[str, str]] = set()
    for i, r in enumerate(body.rows, start=1):
        try:
            a = await db.get(Account, r.account_id)
            if a is None or a.company_id not in ctx.company_ids:
                raise AppError("NOT_FOUND", "Account not found.")
            ctx.need("pospay.issue", a.id)
            if not r.check_number.isdigit() or len(r.check_number) > 12:
                raise AppError("VALIDATION_ERROR", "The check number must be 1 to 12 digits.")
            key = (a.id, r.check_number)
            if key in seen:
                raise AppError("VALIDATION_ERROR", "This check number appears twice in the request.")
            seen.add(key)
            ex = await db.scalar(select(CheckIssue).where(CheckIssue.account_id == a.id, CheckIssue.check_number == r.check_number).order_by(CheckIssue.created_at.desc()))
            try:
                amt = Decimal(r.amount) if r.amount else None
            except InvalidOperation as e:
                raise AppError("VALIDATION_ERROR", "The amount is not a number.") from e
            if amt is not None and amt <= 0:
                raise AppError("VALIDATION_ERROR", "The amount must be above zero.")
            if ex is None:
                if r.void:
                    raise AppError("NOT_FOUND", "There is no issued check with this number to void.")
                if amt is None or not r.issue_date:
                    raise AppError("VALIDATION_ERROR", "A new check needs an amount and an issue date.")
                date.fromisoformat(r.issue_date)
                db.add(CheckIssue(id=uuid7(), company_id=a.company_id, account_id=a.id, check_number=r.check_number, amount=amt, issue_date=r.issue_date, payee_name=r.payee_name,
                                  additional_payees=r.additional_payees, status="outstanding", source="manual", created_by=ctx.user_id))
                counts["added"] += 1
                results.append({"row": i, "check_number": r.check_number, "result": "added"})
                continue
            if ex.status == "paid":
                raise AppError("INVALID_TRANSITION", "A paid check cannot be changed.")
            changed = False
            if r.void and not ex.void:
                ex.void, ex.status, changed = True, "void", True
                counts["voided"] += 1
            elif not r.void:
                for f, v in (("amount", amt), ("issue_date", r.issue_date), ("payee_name", r.payee_name)):
                    if v is not None and getattr(ex, f) != v:
                        setattr(ex, f, v)
                        changed = True
                if r.additional_payees and ex.additional_payees != r.additional_payees:
                    ex.additional_payees, changed = r.additional_payees, True
                if changed:
                    counts["edited"] += 1
            if changed and ex.arps_status in ("sent", "acked"):
                ex.arps_status = "correction"  # picked up by FI-073
                counts["corrections"] += 1
            results.append({"row": i, "check_number": r.check_number, "result": "voided" if r.void else ("edited" if changed else "unchanged"), "correction": changed and ex.arps_status == "correction"})
        except (AppError, ValueError) as e:
            results.append({"row": i, "check_number": r.check_number, "result": "error", "reason": getattr(e, "message", str(e))})
    await audit(db, ctx, "pospay.issue_bulk", "check_issue", None, after=counts)
    return {**counts, "errors": sum(1 for x in results if x["result"] == "error"), "results": results}


@router.get("/check-issues/search")
async def search_issues(account_id: str | None = None, status: str | None = None, check_number: str | None = None, amount_min: str | None = None, amount_max: str | None = None,
                        date_from: str | None = None, date_to: str | None = None, q: str | None = None, limit: int = Query(200, le=1000),
                        ctx: Ctx = Depends(require("pospay.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Issue search with a duplicate-number warning per row (the same number twice on an account)."""
    st = select(CheckIssue).where(CheckIssue.company_id.in_(ctx.company_ids))
    if account_id:
        st = st.where(CheckIssue.account_id == account_id)
    if status:
        st = st.where(CheckIssue.status == ("outstanding" if status == "issued" else status))
    if check_number:
        st = st.where(CheckIssue.check_number == check_number)
    if amount_min:
        st = st.where(CheckIssue.amount >= Decimal(amount_min))
    if amount_max:
        st = st.where(CheckIssue.amount <= Decimal(amount_max))
    if date_from:
        st = st.where(CheckIssue.issue_date >= date_from)
    if date_to:
        st = st.where(CheckIssue.issue_date <= date_to)
    if q:
        st = st.where(CheckIssue.payee_name.ilike(f"%{q}%"))
    rows = (await db.scalars(st.order_by(CheckIssue.issue_date.desc()).limit(limit))).all()
    dupes = {(a, n) for a, n, c in (await db.execute(select(CheckIssue.account_id, CheckIssue.check_number, func.count()).where(CheckIssue.company_id.in_(ctx.company_ids))
                                                     .group_by(CheckIssue.account_id, CheckIssue.check_number).having(func.count() > 1))).all()}
    return {"items": [{**to_dict(r), "duplicate_number": (r.account_id, r.check_number) in dupes} for r in rows], "total": len(rows)}


# ---- one Fraud Center (NOTE-14) ---------------------------------------------------------------------------------------------------------------
@router.get("/fraud-center")
async def fraud_center(tab: str = Query("check", pattern="^(check|ach|teller|decided|history)$"), account_id: str | None = None, reason: str | None = None, amount_min: str | None = None,
                       amount_max: str | None = None, presented_from: str | None = None, presented_to: str | None = None, payee: str | None = None, ach_company_id: str | None = None,
                       sec_code: str | None = None, decided_by: str | None = None, limit: int = Query(200, le=1000), ctx: Ctx = Depends(require(any_of=["pospay.view", "achfilter.view"])),
                       db: AsyncSession = Depends(get_db, scope="function")):
    """Check, ACH and teller exceptions, decided today and history in one place with shared filters."""
    from app.core.clock import clock
    from app.entitlements import service as ents

    q = select(PPException).where(PPException.company_id.in_(ctx.company_ids))
    allowed = ents.allowed_accounts(ctx.ent, "pospay.decision")
    if allowed is not None:
        q = q.where(PPException.account_id.in_(allowed))
    today = clock.today().isoformat()
    if tab == "check":
        q = q.where(PPException.status == "open", PPException.kind == "check", ~PPException.presented_item_id.in_(select(PresentedItem.id).where(PresentedItem.channel == "teller")) | PPException.presented_item_id.is_(None))
    elif tab == "teller":
        q = q.where(PPException.status == "open", PPException.kind == "check", PPException.presented_item_id.in_(select(PresentedItem.id).where(PresentedItem.channel == "teller")))
    elif tab == "ach":
        q = q.where(PPException.status == "open", PPException.kind == "ach")
    elif tab == "decided":
        q = q.where(PPException.status != "open", func.substr(PPException.decision_at, 1, 10) == today)
    else:
        q = q.where(PPException.status != "open")
    for cond, val in ((PPException.account_id == account_id, account_id), (PPException.ach_entry_ref.is_not(None) & (PPException.originator_company_id == ach_company_id), ach_company_id),
                      (PPException.sec_code == sec_code, sec_code), (PPException.decision_by == decided_by, decided_by)):
        if val:
            q = q.where(cond)
    if amount_min:
        q = q.where(PPException.amount >= Decimal(amount_min))
    if amount_max:
        q = q.where(PPException.amount <= Decimal(amount_max))
    if presented_from:
        q = q.where(PPException.exception_date >= presented_from)
    if presented_to:
        q = q.where(PPException.exception_date <= presented_to)
    if payee:
        q = q.where(or_(PPException.payee_name.ilike(f"%{payee}%"), PPException.originator_name.ilike(f"%{payee}%")))
    rows = (await db.scalars(q.order_by(PPException.amount.desc()).limit(limit))).all()
    if reason:
        rows = [r for r in rows if reason in (r.reason_codes or [])]
    counts = {}
    for t, cond in (("check", (PPException.kind == "check")), ("ach", PPException.kind == "ach")):
        counts[t] = await db.scalar(select(func.count()).select_from(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open", cond)) or 0
    return {"tab": tab, "items": [to_dict(r) for r in rows], "open_counts": counts, "actions": ["pay", "return", "bulk_decide", "note", "view_image", "view_issue", "open_case"]}


class NoteIn(BaseModel):
    note: str = Field(min_length=1, max_length=400)


@router.post("/fraud-center/{eid}/note")
async def add_note(eid: str, body: NoteIn, ctx: Ctx = Depends(require(any_of=["pospay.view", "achfilter.view"])), db: AsyncSession = Depends(get_db, scope="function")):
    e = await db.get(PPException, eid)
    if e is None or e.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Exception not found.")
    await audit(db, ctx, "fraud_center.note", "pp_exception", e.id, after={"note": body.note}, company_id=e.company_id)
    return {"ok": True, "at": utcnow().isoformat()}


# ---- ARPS issue feed (FI-071 out, FI-074 ack) -----------------------------------------------------------------------------------------------------
async def issues_to_send(s: AsyncSession) -> tuple[list[CheckIssue], list[CheckIssue]]:
    new = list((await s.scalars(select(CheckIssue).where(CheckIssue.arps_status == "not_sent", CheckIssue.status.in_(("outstanding", "void"))).limit(50000))).all())
    corr = list((await s.scalars(select(CheckIssue).where(CheckIssue.arps_status == "correction"))).all())
    return new, corr
