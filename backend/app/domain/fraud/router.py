"""Client-facing fraud & security endpoints (FRD-03..07, FRD-10, FRD-15)."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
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
from app.domain.fraud import cases
from app.models.fraud import FraudCase, FraudCaseLink, FraudCaseNote, FraudRule, RiskAssessment
from app.models.identity import Device, User
from app.models.ops import PPException
from app.models.payments import Payment

router = APIRouter(tags=["fraud"])
CLIENT_RULE_TYPES = {
    "intl_callback": ("International wires over a threshold need call-back", {"min_amount": 250000}, "callback"),
    "new_payee_large": ("New payee over a threshold is held", {"min_amount": 100000, "payee_age_days": 7}, "hold"),
    "round_amount": ("Large round amounts are held", {"min_amount": 50000, "multiple": 10000}, "hold"),
    "velocity_count": ("Too many payments in a short time", {"window_min": 60, "max": 8}, "hold"),
}


def public_case(c: FraudCase, notes: list[FraudCaseNote] | None = None) -> dict:
    d = to_dict(c, exclude={"assignee_id", "scenario", "created_by"})
    if notes is not None:
        d["messages"] = [{"id": n.id, "author": n.author_type, "body": n.body, "at": n.created_at.isoformat()} for n in notes if not n.internal]
    return d


@router.get("/fraud/overview")
async def overview(ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-15 landing: open exceptions, held payments, recent risk events, security score."""
    held = (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status == "ON_HOLD", Payment.hold_type.in_(("fraud", "callback", "sanctions"))).order_by(Payment.updated_at.desc()).limit(20))).all()
    exc = (await db.execute(select(func.count(), func.coalesce(func.sum(PPException.amount), 0)).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open"))).one()
    open_cases = (await db.scalars(select(FraudCase).where(FraudCase.company_id.in_(ctx.company_ids), FraudCase.status.in_(cases.OPEN)).order_by(FraudCase.created_at.desc()).limit(10))).all()
    risk_events = await _risk_events(db, ctx)
    return {"open_exceptions": exc[0], "open_exceptions_amount": str(exc[1]), "held_payments": [_held(p) for p in held], "cases": [public_case(c) for c in open_cases], "risk_events": risk_events,
            "security": await cases.security_score(db, ctx)}


async def _risk_events(s: AsyncSession, ctx: Ctx) -> list[dict]:
    from app.models.platform import AuditEvent

    rows = (await s.scalars(select(AuditEvent).where(AuditEvent.company_id.in_(ctx.company_ids), AuditEvent.action.in_(("auth.new_device", "payee.bank_changed", "payee.updated", "auth.login_failed", "admin.entitlements_changed", "auth.mfa_reset",
                                                                                                                                          "auth.password_changed", "fraud.reported")))
                              .order_by(AuditEvent.seq.desc()).limit(15))).all()
    labels = {"auth.new_device": "Sign-in from a new device", "payee.bank_changed": "Payee bank details changed", "payee.updated": "Payee changed", "auth.login_failed": "Failed sign-in",
              "admin.entitlements_changed": "Entitlements changed", "auth.mfa_reset": "MFA reset", "auth.password_changed": "Password changed", "fraud.reported": "Fraud reported"}
    return [{"at": r.occurred_at.isoformat(), "kind": r.action, "label": labels.get(r.action, r.action), "object_type": r.object_type, "object_id": r.object_id} for r in rows]


def _held(p: Payment) -> dict:
    f = sorted([x for x in (p.risk_factors_json or []) if x.get("client_visible", True) and x.get("points", 0) > 0], key=lambda x: -x["points"])[:2]
    return {"id": p.id, "reference": p.reference, "amount": format(p.amount, "f"), "currency": p.currency, "payee_name": p.payee_name, "rail": p.rail, "hold_type": p.hold_type, "score": p.risk_score, "band": p.risk_band,
            "summary": " ".join(x["reason"] for x in f) or "Held for a security review.", "case_id": p.fraud_case_id, "since": p.updated_at.isoformat(),
            "awaiting_you": p.hold_type in ("fraud", "callback")}


@router.get("/fraud/held")
async def held(ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status == "ON_HOLD", Payment.hold_type.in_(("fraud", "callback", "sanctions"))).order_by(Payment.updated_at.desc()))).all()
    return {"items": [_held(p) for p in rows]}


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(confirm|deny)$")


@router.post("/fraud/held/{pid}/respond")
async def respond(pid: str, body: DecisionIn, ctx: Ctx = Depends(require("fraud.callback")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-10: confirm or deny a held payment out-of-band."""
    p = await get_scoped(db, ctx, Payment, pid)
    await cases.client_decision(db, ctx, p, body.decision)
    return _held(p) | {"status": p.status}


@router.get("/fraud/security-score")
async def security_score(ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await cases.security_score(db, ctx)


@router.get("/fraud/devices")
async def devices(ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Recent devices seen for the company's users (new-device events)."""
    rows = (await db.execute(select(Device, User.display_name).join(User, User.id == Device.user_id).where(User.company_id.in_(ctx.company_ids)).order_by(Device.first_seen.desc()).limit(30))).all()
    return {"items": [{"id": d.id, "user": n, "label": d.label, "first_seen": d.first_seen.isoformat() if d.first_seen else None, "last_seen": d.last_seen.isoformat() if d.last_seen else None, "trusted": d.trusted} for d, n in rows]}


# -------- cases (FRD-06/07)
class ReportIn(BaseModel):
    object_type: str = Field(pattern="^(payment|transaction)$")
    object_id: str
    reason: str = Field(min_length=5, max_length=500)


@router.post("/fraud/report")
async def report(body: ReportIn, ctx: Ctx = Depends(require("fraud.report")), db: AsyncSession = Depends(get_db, scope="function")):
    """'I think this is fraud' on any payment or transaction."""
    c = await cases.client_report(db, ctx, body.object_type, body.object_id, body.reason)
    return public_case(c)


@router.get("/fraud/cases")
async def list_cases(status: str | None = None, limit: int = Query(100, le=500), ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FraudCase).where(FraudCase.company_id.in_(ctx.company_ids))
    if status == "open":
        stmt = stmt.where(FraudCase.status.in_(cases.OPEN))
    elif status:
        stmt = stmt.where(FraudCase.status == status)
    rows = (await db.scalars(stmt.order_by(FraudCase.created_at.desc()).limit(limit))).all()
    return {"items": [public_case(c) for c in rows]}


@router.get("/fraud/cases/{cid}")
async def get_case(cid: str, ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    c = await get_scoped(db, ctx, FraudCase, cid)
    notes = (await db.scalars(select(FraudCaseNote).where(FraudCaseNote.case_id == c.id).order_by(FraudCaseNote.created_at))).all()
    links = (await db.scalars(select(FraudCaseLink).where(FraudCaseLink.case_id == c.id))).all()
    return {**public_case(c, list(notes)), "links": [{"type": l.object_type, "id": l.object_id} for l in links]}


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.post("/fraud/cases/{cid}/messages")
async def post_message(cid: str, body: MessageIn, ctx: Ctx = Depends(require("fraud.report")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-07: secure messaging thread with the bank on a case."""
    c = await get_scoped(db, ctx, FraudCase, cid)
    if c.status.startswith("closed"):
        raise AppError("INVALID_TRANSITION", "This case is closed.")
    db.add(FraudCaseNote(id=uuid7(), case_id=c.id, author_id=ctx.user_id, author_type="client", body=body.body, internal=False))
    await audit(db, ctx, "fraud.case_message", "fraud_case", c.id)
    return {"ok": True}


# -------- company-specific rules (FRD-04)
class CompanyRuleIn(BaseModel):
    type: str
    min_amount: str | None = None
    action: str | None = Field(default=None, pattern="^(hold|callback|score)$")
    max: int | None = None
    window_min: int | None = None


@router.get("/fraud/company-rules")
async def company_rules(ctx: Ctx = Depends(require("fraud.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(FraudRule).where(FraudRule.company_id == ctx.company_id).order_by(FraudRule.created_at))).all()
    return {"items": [to_dict(r) for r in rows], "types": {k: {"label": v[0], "defaults": v[1], "action": v[2]} for k, v in CLIENT_RULE_TYPES.items()}}


@router.post("/fraud/company-rules")
async def add_company_rule(body: CompanyRuleIn, ctx: Ctx = Depends(require("admin.settings.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.type not in CLIENT_RULE_TYPES:
        raise AppError("VALIDATION_ERROR", "Unknown rule type.")
    label, default, act = CLIENT_RULE_TYPES[body.type]
    cond = dict(default)
    if body.min_amount:
        try:
            if Decimal(body.min_amount) <= 0:
                raise ValueError
        except (ValueError, ArithmeticError):
            raise AppError("VALIDATION_ERROR", "Enter an amount greater than zero.") from None
        cond["min_amount"] = float(Decimal(body.min_amount))
    if body.max:
        cond["max"] = body.max
    if body.window_min:
        cond["window_min"] = body.window_min
    action = body.action or act
    r = FraudRule(id=uuid7(), code=body.type, company_id=ctx.company_id, name=f"{label} (company rule)", description=label, conditions_json=cond, weight=0 if action in ("callback", "hold") else 200,
                  action=action, rule_version=1, active=True, status="active", created_by=ctx.user_id)
    db.add(r)
    await audit(db, ctx, "fraud.company_rule_added", "fraud_rule", r.id, after={"type": body.type, "conditions": cond, "action": action})
    return to_dict(r)


@router.delete("/fraud/company-rules/{rid}")
async def delete_company_rule(rid: str, ctx: Ctx = Depends(require("admin.settings.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(FraudRule, rid)
    if r is None or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "Rule not found.")
    await db.delete(r)
    await audit(db, ctx, "fraud.company_rule_deleted", "fraud_rule", rid)
    return {"ok": True}


@router.get("/payments/{pid}/risk")
async def payment_risk(pid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FRD-03: client approvers see the summary only."""
    p = await get_scoped(db, ctx, Payment, pid)
    top = sorted([f for f in (p.risk_factors_json or []) if f.get("client_visible", True) and f.get("points", 0) > 0], key=lambda f: -f["points"])[:3]
    return {"score": p.risk_score, "band": p.risk_band, "summary": " ".join(f["reason"] for f in top[:2]) or None, "reasons": [f["reason"] for f in top]}


_ = (RiskAssessment, clock)
