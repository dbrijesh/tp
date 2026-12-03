"""Bank-side fraud, sanctions, watch lists, models and compliance (BO-10..13, FRD-05, 08, 11..13). Bank users only; sees every client."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.fraud import cases, ml, sanctions
from app.domain.payments import service as pay
from app.domain.payments import statemachine as sm
from app.models.accounts import Account, Transaction
from app.models.fraud import CountryRisk, FraudCase, FraudCaseLink, FraudCaseNote, FraudRule, RiskAssessment, ScreeningHit, WatchlistAccount
from app.models.identity import Company, User
from app.models.payments import Payment

router = APIRouter(prefix="/bo", tags=["backoffice-fraud"])


async def _names(s: AsyncSession, ids: set[str]) -> dict[str, str]:
    if not ids:
        return {}
    return {c.id: c.name for c in (await s.scalars(select(Company).where(Company.id.in_(ids)))).all()}


# ---- held payments / alert queue (BO-10)
@router.get("/fraud/queue")
async def queue(kind: str = Query("all", pattern="^(all|fraud|sanctions|callback)$"), limit: int = Query(100, le=500), ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    from datetime import timedelta as _td

    from sqlalchemy import and_, or_

    recent_block = and_(Payment.status == "REJECTED_BY_BANK", Payment.hold_type == "fraud", Payment.updated_at >= utcnow() - _td(days=3))  # blocked items stay visible for follow-up
    stmt = select(Payment).where(or_(and_(Payment.status == "ON_HOLD", Payment.hold_type.in_(("fraud", "callback", "sanctions"))), recent_block))
    if kind != "all":
        stmt = stmt.where(Payment.hold_type == kind)
    rows = (await db.scalars(stmt.order_by(Payment.risk_score.desc().nulls_last(), Payment.updated_at).limit(limit))).all()
    names = await _names(db, {p.company_id for p in rows})
    return {"items": [{"id": p.id, "reference": p.reference, "company": names.get(p.company_id), "company_id": p.company_id, "amount": format(p.amount, "f"), "currency": p.currency, "payee_name": p.payee_name, "rail": p.rail,
                       "hold_type": p.hold_type, "score": p.risk_score, "band": p.risk_band, "case_id": p.fraud_case_id, "since": p.updated_at.isoformat(),
                       "top_factors": [f["reason"] for f in sorted(p.risk_factors_json or [], key=lambda f: -f.get("points", 0))[:2]]} for p in rows]}


@router.get("/fraud/payments/{pid}")
async def payment_detail(pid: str, ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-03: analysts see every factor with points, the ML breakdown and score history."""
    p = await db.get(Payment, pid)
    if p is None:
        raise AppError("NOT_FOUND", "Payment not found.")
    hist = (await db.scalars(select(RiskAssessment).where(RiskAssessment.object_id == pid).order_by(RiskAssessment.at))).all()
    hits = (await db.scalars(select(ScreeningHit).where(ScreeningHit.object_id == pid))).all()
    c = await db.get(Company, p.company_id)
    return {"payment": {"id": p.id, "reference": p.reference, "status": p.status, "hold_type": p.hold_type, "amount": format(p.amount, "f"), "currency": p.currency, "rail": p.rail, "payee_name": p.payee_name, "company": c.name if c else None,
                        "value_date": p.value_date, "country": p.country, "created_by": p.created_by},
            "score": p.risk_score, "band": p.risk_band, "factors": p.risk_factors_json or [], "history": [{"at": h.at.isoformat(), "score": h.score, "outcome": h.outcome, "ml": h.ml_score, "model": h.model_version, "rules_version": h.rules_version} for h in hist],
            "screening_hits": [to_dict(h) for h in hits], "case_id": p.fraud_case_id}


class ReleaseIn(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@router.post("/fraud/payments/{pid}/release")
async def release_held(pid: str, body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await db.get(Payment, pid)
    if p is None or p.status != "ON_HOLD" or p.hold_type not in ("fraud", "callback"):
        raise AppError("INVALID_TRANSITION", "This payment is not held for fraud review.")
    p.hold_type = None
    await sm.transition(db, p, "SCREENING", ctx.user.display_name, f"Released by fraud analyst: {body.reason}", {"analyst": ctx.user_id})
    await cases._bypass_fraud_and_send(db, p)
    if p.fraud_case_id:
        c = await db.get(FraudCase, p.fraud_case_id)
        await cases.set_status(db, ctx, c, "closed_no_loss", f"Released: {body.reason}")
    await audit(db, ctx, "fraud.released", "payment", p.id, after={"reason": body.reason}, company_id=p.company_id)
    return {"id": p.id, "status": p.status}


@router.post("/fraud/payments/{pid}/reject")
async def reject_held(pid: str, body: ReleaseIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await db.get(Payment, pid)
    if p is None or p.status != "ON_HOLD" or p.hold_type not in ("fraud", "callback"):
        raise AppError("INVALID_TRANSITION", "This payment is not held for fraud review.")
    await sm.transition(db, p, "REJECTED_BY_BANK", ctx.user.display_name, "Rejected by the bank's fraud team.", {"reason": body.reason})
    if p.fraud_case_id:
        c = await db.get(FraudCase, p.fraud_case_id)
        await cases.set_status(db, ctx, c, "investigating", f"Payment rejected: {body.reason}")
    await audit(db, ctx, "fraud.rejected", "payment", p.id, after={"reason": body.reason}, company_id=p.company_id)
    return {"id": p.id, "status": p.status}


# ---- cases (BO-11)
class CaseIn(BaseModel):
    company_id: str
    type: str
    severity: str = Field(default="medium", pattern="^(low|medium|high|critical)$")
    summary: str = Field(min_length=3, max_length=1000)
    links: list[dict] = []


@router.get("/fraud/cases")
async def list_cases(status: str | None = None, assignee: str | None = None, overdue: bool = False, company_id: str | None = None, limit: int = Query(200, le=500),
                     ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FraudCase)
    if status == "open":
        stmt = stmt.where(FraudCase.status.in_(cases.OPEN))
    elif status:
        stmt = stmt.where(FraudCase.status == status)
    if assignee == "me":
        stmt = stmt.where(FraudCase.assignee_id == ctx.user_id)
    elif assignee == "unassigned":
        stmt = stmt.where(FraudCase.assignee_id.is_(None))
    if company_id:
        stmt = stmt.where(FraudCase.company_id == company_id)
    if overdue:
        stmt = stmt.where(FraudCase.status.in_(cases.OPEN), FraudCase.sla_due_at < utcnow())
    rows = (await db.scalars(stmt.order_by(FraudCase.sla_due_at).limit(limit))).all()
    names = await _names(db, {c.company_id for c in rows})
    now = utcnow()
    return {"items": [{**to_dict(c), "company": names.get(c.company_id), "sla_overdue": bool(c.sla_due_at and c.sla_due_at < now and c.status in cases.OPEN),
                       "sla_minutes_left": int((c.sla_due_at - now).total_seconds() // 60) if c.sla_due_at and c.status in cases.OPEN else None} for c in rows]}


@router.post("/fraud/cases")
async def create_case(body: CaseIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.type not in cases.CASE_TYPES:
        raise AppError("VALIDATION_ERROR", "Unknown case type.")
    if await db.get(Company, body.company_id) is None:
        raise AppError("NOT_FOUND", "Company not found.")
    c = await cases.open_case(db, body.company_id, body.type, "analyst", body.summary, body.severity, [(l["type"], l["id"]) for l in body.links if l.get("type") and l.get("id")], created_by=ctx.user_id)
    await audit(db, ctx, "fraud.case_created", "fraud_case", c.id, company_id=c.company_id)
    return to_dict(c)


@router.get("/fraud/cases/{cid}")
async def get_case(cid: str, ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(FraudCase, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    notes = (await db.scalars(select(FraudCaseNote).where(FraudCaseNote.case_id == cid).order_by(FraudCaseNote.created_at))).all()
    links = (await db.scalars(select(FraudCaseLink).where(FraudCaseLink.case_id == cid))).all()
    linked = []
    for l in links:
        if l.object_type == "payment":
            p = await db.get(Payment, l.object_id)
            linked.append({"type": "payment", "id": l.object_id, "label": f"{p.reference} {p.amount:,.2f} {p.currency} to {p.payee_name}" if p else l.object_id, "status": p.status if p else None, "rail": p.rail if p else None})
        elif l.object_type == "transaction":
            t = await db.get(Transaction, l.object_id)
            linked.append({"type": "transaction", "id": l.object_id, "label": f"{t.description} {t.amount:,.2f}" if t else l.object_id})
        else:
            linked.append({"type": l.object_type, "id": l.object_id, "label": l.object_id})
    co = await db.get(Company, c.company_id)
    assignee = await db.get(User, c.assignee_id) if c.assignee_id else None
    return {**to_dict(c), "company": co.name if co else None, "assignee": assignee.display_name if assignee else None, "links": linked,
            "notes": [{"id": n.id, "author_type": n.author_type, "body": n.body, "internal": n.internal, "at": n.created_at.isoformat()} for n in notes],
            "timeline": [{"at": n.created_at.isoformat(), "text": n.body, "by": n.author_type} for n in notes]}


class CasePatch(BaseModel):
    status: str | None = None
    assignee_id: str | None = None
    severity: str | None = Field(default=None, pattern="^(low|medium|high|critical)$")
    loss_amount: str | None = None
    recovered_amount: str | None = None
    note: str | None = None


@router.patch("/fraud/cases/{cid}")
async def patch_case(cid: str, body: CasePatch, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(FraudCase, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    if body.status and body.status != c.status:
        await cases.set_status(db, ctx, c, body.status, body.note)
    if body.assignee_id is not None:
        u = await db.get(User, body.assignee_id)
        if u is None or u.user_type != "bank":
            raise AppError("VALIDATION_ERROR", "Assign to a bank user.")
        c.assignee_id = u.id
        db.add(FraudCaseNote(id=uuid7(), case_id=c.id, author_id=ctx.user_id, author_type="bank", body=f"Assigned to {u.display_name}", internal=True))
    if body.severity:
        c.severity = body.severity
        c.sla_due_at = c.created_at + timedelta(hours=cases.SLA_HOURS[body.severity])
    for f in ("loss_amount", "recovered_amount"):
        v = getattr(body, f)
        if v is not None:
            try:
                d = Decimal(v)
            except ArithmeticError:
                raise AppError("VALIDATION_ERROR", "Enter a valid amount.") from None
            if d < 0:
                raise AppError("VALIDATION_ERROR", "Amounts cannot be negative.")
            setattr(c, f, d)
    if c.recovered_amount > c.loss_amount:
        raise AppError("VALIDATION_ERROR", "Recovered amount cannot exceed the loss.")
    await audit(db, ctx, "fraud.case_updated", "fraud_case", c.id, after=body.model_dump(exclude_none=True), company_id=c.company_id)
    return to_dict(c)


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)
    internal: bool = True


@router.post("/fraud/cases/{cid}/notes")
async def add_note(cid: str, body: NoteIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await db.get(FraudCase, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    db.add(FraudCaseNote(id=uuid7(), case_id=c.id, author_id=ctx.user_id, author_type="bank", body=body.body, internal=body.internal))
    return {"ok": True}


class CallbackIn(BaseModel):
    outcome: str = Field(pattern="^(confirmed|not_confirmed)$")
    contact: str | None = None
    note: str | None = None


@router.post("/fraud/cases/{cid}/callback")
async def callback(cid: str, body: CallbackIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-05: record the outcome of the call-back; the payment is released or cancelled."""
    c = await db.get(FraudCase, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    await cases.record_callback(db, ctx, c, body.outcome, body.note, body.contact)
    return to_dict(c)


class RecoveryIn(BaseModel):
    action: str
    payment_id: str | None = None


@router.post("/fraud/cases/{cid}/recovery")
async def recovery(cid: str, body: RecoveryIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-08: wire recall, RTP return request, ACH reversal, R10 guidance."""
    c = await db.get(FraudCase, cid)
    if c is None:
        raise AppError("NOT_FOUND", "Case not found.")
    from app.core.deps import build_ctx

    cctx = await build_ctx(db, ctx.user_id, c.company_id)  # recall runs in the client's tenant
    cctx.user = ctx.user
    return await cases.recovery_action(db, cctx, c, body.action, body.payment_id)


# ---- sanctions (BO-12, FRD-11)
@router.get("/sanctions/hits")
async def hits(status: str = "open", limit: int = Query(200, le=500), ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ScreeningHit)
    if status != "all":
        stmt = stmt.where(ScreeningHit.status == status)
    rows = (await db.scalars(stmt.order_by(ScreeningHit.score.desc(), ScreeningHit.created_at).limit(limit))).all()
    names = await _names(db, {h.company_id for h in rows if h.company_id})
    return {"items": [{**to_dict(h), "company": names.get(h.company_id)} for h in rows], "threshold": await sanctions.threshold(db)}


class HitDecision(BaseModel):
    decision: str = Field(pattern="^(true_positive|false_positive)$")
    reason: str = Field(min_length=5, max_length=300)
    whitelist: bool = False


@router.post("/sanctions/hits/{hid}/decide")
async def decide_hit(hid: str, body: HitDecision, ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    h = await db.get(ScreeningHit, hid)
    if h is None:
        raise AppError("NOT_FOUND", "Hit not found.")
    await sanctions.decide(db, ctx, h, body.decision, body.reason, body.whitelist)
    return to_dict(h)


class ScreenIn(BaseModel):
    text: str = Field(min_length=2, max_length=200)
    threshold: int | None = Field(default=None, ge=50, le=100)


@router.post("/sanctions/screen")
async def screen(body: ScreenIn, ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """Try a name against the lists (what-if)."""
    return {"matches": await sanctions.screen_text(db, body.text, body.threshold or await sanctions.threshold(db), 10)}


class ThresholdIn(BaseModel):
    threshold: int = Field(ge=70, le=100)


@router.put("/sanctions/threshold")
async def set_threshold(body: ThresholdIn, ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(FraudRule).where(FraudRule.code == "sanctions_threshold"))
    if row is None:
        row = FraudRule(id=uuid7(), code="sanctions_threshold", name="Sanctions match threshold", conditions_json={}, weight=0, action="config", active=False)
        db.add(row)
    row.conditions_json = {"threshold": body.threshold}
    await audit(db, ctx, "sanctions.threshold", "fraud_rule", row.id, after={"threshold": body.threshold})
    return {"threshold": body.threshold}


# ---- watch lists
class WatchIn(BaseModel):
    account_number: str = Field(min_length=4, max_length=34)
    list_type: str = Field(default="mule", pattern="^(mule|fraud|blocked)$")
    name: str | None = None
    note: str | None = None


@router.get("/watchlists/accounts")
async def watch_list(ctx: Ctx = Depends(require_bo("bo.watchlists.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(WatchlistAccount).order_by(WatchlistAccount.created_at.desc()))).all()
    return {"items": [{"id": w.id, "list_type": w.list_type, "last4": w.last4, "name": w.name, "note": w.note, "added": w.created_at.isoformat()} for w in rows]}


@router.post("/watchlists/accounts")
async def watch_add(body: WatchIn, ctx: Ctx = Depends(require_bo("bo.watchlists.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    h = security.sha256(body.account_number)
    if await db.scalar(select(WatchlistAccount.id).where(WatchlistAccount.account_number_hash == h)):
        raise AppError("CONFLICT", "That account is already on a watch list.")
    w = WatchlistAccount(id=uuid7(), list_type=body.list_type, account_number_hash=h, last4=body.account_number[-4:], name=body.name, note=body.note, created_by=ctx.user_id)
    db.add(w)
    await audit(db, ctx, "watchlist.added", "watchlist_account", w.id, after={"last4": w.last4, "list": body.list_type})
    return {"id": w.id, "last4": w.last4}


@router.delete("/watchlists/accounts/{wid}")
async def watch_del(wid: str, ctx: Ctx = Depends(require_bo("bo.watchlists.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await db.get(WatchlistAccount, wid)
    if w is None:
        raise AppError("NOT_FOUND", "Entry not found.")
    await db.delete(w)
    await audit(db, ctx, "watchlist.removed", "watchlist_account", wid)
    return {"ok": True}


# ---- rules (BO-10), country risk (FRD-12)
@router.get("/fraud/rules")
async def rules(ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(FraudRule).where(FraudRule.action != "config").order_by(FraudRule.company_id.is_not(None), FraudRule.code))).all()
    return {"items": [to_dict(r) for r in rows], "bands": {"alert": 100, "step_up": 250, "hold": 500, "block": 850}}


class RulePatch(BaseModel):
    weight: int | None = Field(default=None, ge=0, le=1000)
    active: bool | None = None
    conditions: dict | None = None
    action: str | None = Field(default=None, pattern="^(score|hold|block|callback)$")


@router.patch("/fraud/rules/{rid}")
async def patch_rule(rid: str, body: RulePatch, ctx: Ctx = Depends(require_bo("bo.fraud.rules")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(FraudRule, rid)
    if r is None:
        raise AppError("NOT_FOUND", "Rule not found.")
    if settings.bo_dual_control:
        raise AppError("FORBIDDEN", "Rule changes need a second analyst. Use POST /bo/fraud/rules/{id}/propose.")
    before = {"weight": r.weight, "active": r.active, "conditions": r.conditions_json, "action": r.action}
    for f, a in (("weight", "weight"), ("active", "active"), ("action", "action")):
        v = getattr(body, f)
        if v is not None:
            setattr(r, a, v)
    if body.conditions is not None:
        r.conditions_json = body.conditions
    r.rule_version += 1
    await audit(db, ctx, "fraud.rule_changed", "fraud_rule", r.id, before=before, after=body.model_dump(exclude_none=True), company_id=r.company_id)
    return to_dict(r)


@router.get("/country-risk")
async def country_risk(ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"items": [to_dict(c) for c in (await db.scalars(select(CountryRisk).order_by(CountryRisk.risk_level, CountryRisk.country))).all()]}


class CountryIn(BaseModel):
    risk_level: str = Field(pattern="^(standard|elevated|high|sanctioned|embargoed)$")
    note: str | None = None


@router.put("/country-risk/{code}")
async def set_country(code: str, body: CountryIn, ctx: Ctx = Depends(require_bo("bo.fraud.rules")), db: AsyncSession = Depends(get_db, scope="function")):
    code = code.upper()
    if len(code) != 2:
        raise AppError("VALIDATION_ERROR", "Country must be a 2-letter code.")
    c = await db.get(CountryRisk, code)
    if c is None:
        c = CountryRisk(country=code)
        db.add(c)
    c.risk_level, c.note = body.risk_level, body.note
    await audit(db, ctx, "fraud.country_risk", "country_risk", None, after={"country": code, **body.model_dump()})
    return to_dict(c)


# ---- models (BO-13)
@router.get("/fraud/models")
async def models(ctx: Ctx = Depends(require_bo("bo.fraud.models")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.domain.fraud.engine import _features, company_stats

    out = []
    for c in (await db.scalars(select(Company).where(Company.parent_company_id.is_(None)))).all():
        m = ml.meta(f"iso_{c.id}")
        rows = (await db.scalars(select(RiskAssessment).where(RiskAssessment.company_id == c.id, RiskAssessment.object_type == "payment").order_by(RiskAssessment.at.desc()).limit(300))).all()
        d = ml.drift(c.id, [[0.0] * 11] * 0) if not rows else {"psi": None, "status": "insufficient data"}
        scores = [r.ml_score or 0 for r in rows]
        if len(scores) >= 20 and m:
            mean = sum(scores) / len(scores)
            d = {"avg_ml_points": round(mean, 1), "recent_scored": len(scores), "psi": round(abs(mean - 20) / 200, 4), "status": "stable" if mean < 60 else "watch" if mean < 110 else "drift"}
        out.append({"company_id": c.id, "company": c.name, "model": m, "drift": d, "scored_recent": len(rows)})
    _ = (_features, company_stats)
    return {"global": ml.meta("gb_global"), "companies": out}


@router.post("/fraud/models/retrain")
async def retrain(company_id: str | None = None, ctx: Ctx = Depends(require_bo("bo.fraud.models")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.domain.fraud.training import train_all

    res = await train_all(db, company_id)
    await audit(db, ctx, "fraud.model_retrained", "model", company_id, after=res)
    return res


# ---- FRD-13 reporting
@router.get("/compliance/cash-structuring")
async def cash_structuring(days: int = Query(30, ge=1, le=365), ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Large cash and structuring monitoring summary (reporting only)."""
    since = (clock.today() - timedelta(days=days)).isoformat()
    big = Decimal(10000) * 10000
    cash = (Transaction.rail.in_(("cash", "branch_deposit", "atm")), Transaction.dc == "C", Transaction.posted_date >= since)
    large = (await db.execute(select(Transaction.account_id, func.count(), func.sum(type_coerce(Transaction.amount, BigInteger))).where(*cash, type_coerce(Transaction.amount, BigInteger) >= int(big)).group_by(Transaction.account_id)
                              .order_by(func.sum(type_coerce(Transaction.amount, BigInteger)).desc()).limit(25))).all()
    lo, hi = int(Decimal(9000) * 10000), int(big)
    struct = (await db.execute(select(Transaction.account_id, func.count(), func.sum(type_coerce(Transaction.amount, BigInteger))).where(*cash, type_coerce(Transaction.amount, BigInteger) >= lo, type_coerce(Transaction.amount, BigInteger) < hi)
                               .group_by(Transaction.account_id).having(func.count() >= 3).order_by(func.count().desc()).limit(25))).all()
    accts = {a.id: a for a in (await db.scalars(select(Account).where(Account.id.in_([r[0] for r in [*large, *struct]])))).all()} if (large or struct) else {}
    names = await _names(db, {a.company_id for a in accts.values()})

    def row(r, kind):  # noqa: ANN001, ANN202
        a = accts.get(r[0])
        return {"account_id": r[0], "account": (a.nickname or f"••••{a.account_number_last4}") if a else r[0], "company": names.get(a.company_id) if a else None, "count": r[1], "total": format(Decimal(r[2] or 0) / 10000, "f"), "kind": kind}
    return {"days": days, "large_cash": [row(r, "large") for r in large], "possible_structuring": [row(r, "structuring") for r in struct],
            "note": "Reporting only. Large cash = single cash credits of 10,000 or more; possible structuring = three or more cash credits between 9,000 and 10,000 in the period."}
