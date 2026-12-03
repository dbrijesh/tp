"""Admin change risk (SPEC_BANK_ADMIN 7.2): the queue of held changes and callbacks, sequence rules, the fraud module link, tuning, and the company's own view of what is held."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.changerisk.service as cr  # noqa: F401  (also registers the event subscriber)
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require, require_bo
from app.core.errors import AppError
from app.models.gov34 import CallbackTask, ChangeRisk, FraudSignal
from app.models.identity import Company, User

router = APIRouter(tags=["change-risk"])


def _row(r: ChangeRisk, names: dict, task: CallbackTask | None = None) -> dict:
    return {"id": r.id, "company_id": r.company_id, "company": names.get(r.company_id), "actor_id": r.actor_id, "change_type": r.change_type, "summary": r.summary, "score": r.score, "band": r.band, "friction": r.friction, "rule": r.rule_key,
            "status": r.status, "reasons": r.reasons_json, "at": r.occurred_at.isoformat(), "callback": {"id": task.id, "status": task.status, "number": task.number_on_file, "due_at": task.due_at.isoformat(), "note": task.outcome_note} if task else None}


async def _names(db: AsyncSession) -> dict:
    return {c.id: c.name for c in (await db.scalars(select(Company))).all()}


@router.get("/sam/change-risk")
async def queue(status: str | None = None, company_id: str | None = None, limit: int = Query(100, ge=1, le=500), ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db_read)):
    from app.domain.sam.foundations import staff_scope

    q = select(ChangeRisk).order_by(ChangeRisk.occurred_at.desc()).limit(limit)
    scope = staff_scope(ctx)
    if scope is not None:
        q = q.where(ChangeRisk.company_id.in_(list(scope) or ["-"]))
    if status:
        q = q.where(ChangeRisk.status == status)
    if company_id:
        q = q.where(ChangeRisk.company_id == company_id)
    rows = (await db.scalars(q)).all()
    tasks = {t.change_risk_id: t for t in (await db.scalars(select(CallbackTask).where(CallbackTask.change_risk_id.in_([r.id for r in rows])))).all()} if rows else {}
    names = await _names(db)
    return {"items": [_row(r, names, tasks.get(r.id)) for r in rows], "open_callbacks": sum(1 for t in tasks.values() if t.status == "open")}


class CallbackIn(BaseModel):
    outcome: str
    note: str


@router.post("/sam/change-risk/callbacks/{tid}")
async def callback(tid: str, body: CallbackIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await cr.decide_callback(db, ctx, tid, body.outcome, body.note)
    return {"status": t.status}


@router.get("/sam/change-risk/rules")
async def rules(ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db_read)):
    return {"rules": [{k: v for k, v in r.items() if k != "tests"} for r in cr.rules()], "tests": cr.run_rule_tests(), "bands": await cr.bands(db), "friction": cr.FRICTION}


class ObserveIn(BaseModel):
    company_id: str
    actor_id: str | None = None
    change_type: str
    summary: str | None = None
    extra: dict | None = None


@router.post("/sam/change-risk/observe")
async def observe(body: ObserveIn, ctx: Ctx = Depends(require_bo("bo.dev.simulator")), db: AsyncSession = Depends(get_db, scope="function")):
    """The demo panel reports an admin change the way another module would, so each rule can be shown."""
    if body.change_type not in cr.types()["labels"]:
        raise AppError("VALIDATION_ERROR", f"A change type is one of: {', '.join(cr.types()['labels'])}.")
    if await db.get(Company, body.company_id) is None:
        raise AppError("NOT_FOUND", "That company does not exist.")
    r = await cr.observe(db, ctx, body.company_id, body.actor_id, body.change_type, summary=body.summary, extra=body.extra)
    return _row(r, await _names(db))


@router.get("/sam/change-risk/tuning")
async def tuning(days: int = Query(30, ge=1, le=365), ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db_read)):
    return {"days": days, "items": await cr.tuning(db, days)}


# ---- the fraud module link --------------------------------------------------------------------------------------------
class SignalIn(BaseModel):
    kind: str
    company_id: str
    user_id: str | None = None
    permission: str | None = None
    days: int = 3
    reason: str = "Signal from the fraud module"


@router.get("/sam/change-risk/signals")
async def signals(direction: str | None = None, ctx: Ctx = Depends(require_bo("bo.fraud.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(FraudSignal).order_by(FraudSignal.at.desc()).limit(100)
    if direction:
        q = q.where(FraudSignal.direction == direction)
    names = await _names(db)
    return {"items": [{"id": x.id, "direction": x.direction, "kind": x.kind, "company": names.get(x.company_id), "action": x.action_taken, "payload": x.payload_json, "at": x.at.isoformat()} for x in (await db.scalars(q)).all()], "kinds": list(cr.SIGNALS)}


@router.post("/sam/change-risk/signals")
async def signal(body: SignalIn, ctx: Ctx = Depends(require_bo("bo.fraud.act")), db: AsyncSession = Depends(get_db, scope="function")):
    s = await cr.receive(db, ctx, body.kind, body.company_id, user_id=body.user_id, permission=body.permission, days=body.days, reason=body.reason)
    return {"id": s.id, "action": s.action_taken}


# ---- the company's own view (SAM-326) ------------------------------------------------------------------------------------
@router.get("/risk/held")
async def my_held(ctx: Ctx = Depends(require("admin.policy")), db: AsyncSession = Depends(get_db_read)):
    """What the bank is holding at this company and why, in plain words."""
    rows = (await db.scalars(select(ChangeRisk).where(ChangeRisk.company_id == ctx.company_id, ChangeRisk.status.in_(("held", "escalated"))).order_by(ChangeRisk.occurred_at.desc()))).all()
    who = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id == ctx.company_id))).all()}
    tasks = {t.change_risk_id: t for t in (await db.scalars(select(CallbackTask).where(CallbackTask.company_id == ctx.company_id))).all()}
    return {"items": [{"id": r.id, "what": r.summary, "by": who.get(r.actor_id), "at": r.occurred_at.isoformat(), "why": "A set of recent changes looks unusual. Until we have spoken to you, new payments are held for your protection." if r.rule_key else "This change looks unusual, so we are checking it with you before payments go out.",
                       "next": f"We will call the number we hold for your company ({tasks[r.id].number_on_file or 'on file'}). If this was not you, tell us when we call." if r.id in tasks else "We will be in touch."} for r in rows]}
