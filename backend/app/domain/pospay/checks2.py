"""Check research lookback and single-check inquiry (SPEC_ENHANCEMENTS NOTE-03, NOTE-04)."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.domain.pospay.router import CheckSearch, _acct, check_search
from app.models.identity import Company
from app.models.ops import CheckIssue, PPException, PresentedItem, StopPayment

router = APIRouter(tags=["checks"])
DEFAULT_LOOKBACK_DAYS = 7 * 365  # SPEC_ENHANCEMENTS 15: seven years; the bank can set 365 to match current policy


async def lookback_days(db: AsyncSession, ctx: Ctx) -> int:
    """Per client, set by the bank in SAM (settings_json.research_lookback_days). The most generous value across the user's companies wins."""
    vals = []
    for c in (await db.scalars(select(Company).where(Company.id.in_(ctx.company_ids)))).all():
        vals.append(int((c.settings_json or {}).get("research_lookback_days", DEFAULT_LOOKBACK_DAYS)))
    return max(vals) if vals else DEFAULT_LOOKBACK_DAYS


@router.get("/checks/lookback")
async def get_lookback(ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    days = await lookback_days(db, ctx)
    return {"days": days, "earliest": (clock.today() - timedelta(days=days)).isoformat()}


@router.post("/checks/research")
async def research(body: CheckSearch, ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-03: the existing check search with the bank's lookback enforced. A request that reaches past the lookback is refused with the earliest allowed date."""
    days = await lookback_days(db, ctx)
    earliest = (clock.today() - timedelta(days=days)).isoformat()
    d = body.date or {}
    if d.get("from") and d["from"] < earliest:
        raise AppError("VALIDATION_ERROR", f"Check research goes back {days} days (to {earliest}). Choose a later start date.")
    if not d.get("from") and not d.get("preset"):
        body.date = {**d, "from": earliest}
    res = await check_search(body, ctx, db)
    return {**res, "lookback_days": days, "earliest": earliest}


class InquiryIn(BaseModel):
    account_id: str
    check_number: str


def _status(issue: CheckIssue | None, stop: StopPayment | None, exc: PPException | None, presented: list[PresentedItem]) -> str:
    if exc is not None and exc.status == "open":
        return "Exception"
    if issue is not None and issue.status == "returned":
        return "Returned"
    if stop is not None and issue is not None and issue.status != "paid":
        return "Stopped"
    if issue is None:
        return "Stopped" if stop else ("Paid" if presented else "Unknown")
    return {"outstanding": "Outstanding", "paid": "Paid", "void": "Voided", "stale": "Stale"}.get(issue.status, "Issued")


@router.post("/checks/inquiry")
async def inquiry(body: InquiryIn, ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-04: status of one check by account and number, with the history across issue file, presentment, exception decision and stops."""
    a = await _acct(db, ctx, body.account_id, "checks.view")
    n = body.check_number.strip()
    issue = await db.scalar(select(CheckIssue).where(CheckIssue.account_id == a.id, CheckIssue.check_number == n).order_by(CheckIssue.created_at.desc()))
    presented = list((await db.scalars(select(PresentedItem).where(PresentedItem.account_id == a.id, PresentedItem.check_number == n).order_by(PresentedItem.presented_date))).all())
    excs = list((await db.scalars(select(PPException).where(PPException.account_id == a.id, PPException.check_number == n).order_by(PPException.created_at))).all())
    stops = [s for s in (await db.scalars(select(StopPayment).where(StopPayment.account_id == a.id, StopPayment.status == "active"))).all()
             if s.kind != "ach" and s.check_from <= n <= (s.check_to or s.check_from)]
    status = _status(issue, stops[0] if stops else None, next((e for e in excs if e.status == "open"), None), presented)
    hist = []
    if issue:
        hist.append({"at": issue.issue_date, "event": "Issued", "detail": f"{format(issue.amount, 'f')} to {issue.payee_name or 'payee not recorded'} ({issue.source})"})
        if issue.void:
            hist.append({"at": issue.updated_at.date().isoformat(), "event": "Voided", "detail": ""})
        if issue.paid_date:
            hist.append({"at": issue.paid_date, "event": "Paid", "detail": ""})
    for p in presented:
        hist.append({"at": p.presented_date, "event": f"Presented ({p.channel}, presentment {p.presentment})", "detail": f"{format(p.amount, 'f')}; {p.match_status.replace('_', ' ')}"})
    for e in excs:
        hist.append({"at": e.exception_date, "event": "Exception raised", "detail": ", ".join(e.reason_codes or [])})
        if e.decision_at:
            hist.append({"at": e.decision_at.date().isoformat(), "event": f"Decision: {e.status}", "detail": e.return_reason or ""})
    for s in stops:
        hist.append({"at": s.created_at.date().isoformat(), "event": f"Stop placed ({s.kind})", "detail": s.reason})
    hist.sort(key=lambda h: h["at"])
    return {"account_id": a.id, "check_number": n, "status": status, "amount": format(issue.amount, "f") if issue else None, "payee": issue.payee_name if issue else None, "history": hist}
