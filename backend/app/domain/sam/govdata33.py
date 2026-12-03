"""Parameters, data map, retention, legal hold and privacy requests (SPEC_BANK_ADMIN 6.5, SAM-295..306)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.models.bank_admin import ConfigObject
from app.models.gov33 import PrivacyRequest, RetentionHold, RetentionRun
from app.models.identity import User
from app.policy import configcore
from app.retention import classes as dc
from app.retention import params33 as pm
from app.retention import privacy as pv
from app.retention import service as rt

router = APIRouter(tags=["retention"])


class ReasonIn(BaseModel):
    reason: str = ""


# ---- parameters ----------------------------------------------------------------------------------------------------
@router.get("/sam/params33")
async def params(ctx: Ctx = Depends(require_bo("bo.params.view")), db: AsyncSession = Depends(get_db_read)):
    out = []
    for k, spec in pm.registry().items():
        vs = await configcore.versions(db, pm.KIND, k)
        act = next((v for v in vs if v.state == "active"), None)
        out.append({**spec, "value": act.body_json["value"] if act else spec["default"], "version": act.n if act else 0, "pending": [{"n": v.n, "state": v.state, "value": v.body_json["value"]} for v in vs if v.state in ("draft", "in_review", "approved", "scheduled")]})
    return {"items": out}


class ParamIn(BaseModel):
    value: object
    comment: str | None = None


@router.post("/sam/params33/{key}")
async def propose_param(key: str, body: ParamIn, ctx: Ctx = Depends(require_bo("bo.params.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = pm.check(key, body.value)
    ver = await configcore.propose(db, ctx, pm.KIND, key, {"value": v}, body.comment, name=pm.registry()[key]["label"])
    return {"key": key, "version": ver.n, "state": ver.state}


@router.post("/sam/params33/{key}/{n}/{step}")
async def param_step(key: str, n: int, step: str, effective: str | None = None, ctx: Ctx = Depends(require_bo("bo.params.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if step == "submit":
        if not ctx.has("bo.params.edit"):
            raise AppError("FORBIDDEN", "You do not have the right to change parameters.")
        return {"state": (await configcore.submit(db, ctx, pm.KIND, key, n)).state}
    if not ctx.has("bo.params.approve"):
        raise AppError("FORBIDDEN", "You do not have the right to approve parameter changes.")
    if step == "approve":
        return {"state": (await configcore.approve(db, ctx, pm.KIND, key, n)).state}
    if step == "activate":
        from datetime import datetime

        when = datetime.fromisoformat(effective) if effective else None
        return {"state": (await configcore.activate(db, ctx, pm.KIND, key, n, when)).state}
    raise AppError("NOT_FOUND", "Use submit, approve or activate.")


@router.get("/sam/params33/{key}/history")
async def param_history(key: str, ctx: Ctx = Depends(require_bo("bo.params.view")), db: AsyncSession = Depends(get_db_read)):
    """SAM-305: every version, who made it and who approved it."""
    if key not in pm.registry():
        raise AppError("NOT_FOUND", "That parameter does not exist.")
    return {"items": [{"n": v.n, "state": v.state, "value": v.body_json["value"], "maker_id": v.maker_id, "checkers": v.checkers_json, "effective_at": v.effective_at.isoformat() if v.effective_at else None,
                       "ended_at": v.ended_at.isoformat() if v.ended_at else None, "comment": v.comment} for v in await configcore.versions(db, pm.KIND, key)]}


# ---- data map and rules --------------------------------------------------------------------------------------------
@router.get("/sam/data-map")
async def data_map(ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await rt.data_map(db), "unclassified": dc.unclassified()}


@router.get("/sam/retention/rules")
async def rules(ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db_read)):
    rs = await rt.rules(db)
    return {"items": sorted(rs.values(), key=lambda r: (r["class"], r["jurisdiction"])), "effective": list(rt.effective(rs).values()), "jobs": sorted(rt.purge.JOBS)}


class RuleIn(BaseModel):
    rule: dict
    comment: str | None = None


@router.post("/sam/retention/rules")
async def propose_rule(body: RuleIn, ctx: Ctx = Depends(require_bo("bo.retention.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    r = rt.validate(dict(body.rule))
    if not r.get("key"):
        raise AppError("VALIDATION_ERROR", "Give the rule a key, such as payment_record_ca.")
    v = await configcore.propose(db, ctx, rt.KIND, r["key"], r, body.comment, name=r["key"])
    return {"key": r["key"], "version": v.n, "state": v.state}


@router.post("/sam/retention/rules/{key}/{n}/{step}")
async def rule_step(key: str, n: int, step: str, ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if step == "submit":
        if not ctx.has("bo.retention.edit"):
            raise AppError("FORBIDDEN", "You do not have the right to change retention rules.")
        return {"state": (await configcore.submit(db, ctx, rt.KIND, key, n)).state}
    if not ctx.has("bo.retention.approve"):
        raise AppError("FORBIDDEN", "You do not have the right to approve retention rules.")
    if step == "approve":
        return {"state": (await configcore.approve(db, ctx, rt.KIND, key, n)).state}
    if step == "activate":
        return {"state": (await configcore.activate(db, ctx, rt.KIND, key, n)).state}
    raise AppError("NOT_FOUND", "Use submit, approve or activate.")


# ---- holds ---------------------------------------------------------------------------------------------------------
@router.get("/sam/retention/holds")
async def holds(ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(RetentionHold).order_by(RetentionHold.created_at.desc()))).all()
    return {"items": [{"id": h.id, "scope_type": h.scope_type, "scope_id": h.scope_id, "reason": h.reason, "requester": h.requester, "review_date": h.review_date, "status": h.status} for h in rows]}


class HoldIn(BaseModel):
    scope_type: str
    scope_id: str
    reason: str
    requester: str
    review_date: str


@router.post("/sam/retention/holds")
async def place(body: HoldIn, ctx: Ctx = Depends(require_bo("bo.retention.hold")), db: AsyncSession = Depends(get_db, scope="function")):
    h = await rt.place_hold(db, ctx, body.scope_type, body.scope_id, body.reason, body.requester, body.review_date)
    return {"id": h.id}


@router.post("/sam/retention/holds/{hid}/release")
async def release(hid: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.retention.hold")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"status": (await rt.release_hold(db, ctx, hid, body.reason)).status}


# ---- runs and certificates -----------------------------------------------------------------------------------------
class RunIn(BaseModel):
    mode: str = "dry"
    classes: list[str] | None = None


def _run(r: RetentionRun) -> dict:
    return {"id": r.id, "mode": r.mode, "status": r.status, "trigger": r.trigger, "total": r.total, "counts": r.counts_json, "skipped": r.skipped_json, "oldest": r.oldest, "newest": r.newest, "keys_hash": r.keys_hash,
            "signature": r.signature, "requested_by": r.requested_by, "approved_by": r.approved_by, "finished_at": r.finished_at.isoformat() if r.finished_at else None, "created_at": r.created_at.isoformat()}


@router.get("/sam/retention/runs")
async def runs(ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [_run(r) for r in (await db.scalars(select(RetentionRun).order_by(RetentionRun.created_at.desc()).limit(50))).all()]}


@router.post("/sam/retention/runs")
async def start_run(body: RunIn, ctx: Ctx = Depends(require_bo("bo.retention.run")), db: AsyncSession = Depends(get_db, scope="function")):
    return _run(await rt.request_run(db, ctx, body.mode, body.classes))


@router.post("/sam/retention/runs/{rid}/approve")
async def approve_run(rid: str, ctx: Ctx = Depends(require_bo("bo.retention.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _run(await rt.approve_run(db, ctx, rid))


@router.get("/sam/retention/runs/{rid}/certificate")
async def certificate(rid: str, ctx: Ctx = Depends(require_bo("bo.retention.view")), db: AsyncSession = Depends(get_db_read)):
    r = await db.get(RetentionRun, rid)
    if r is None:
        raise AppError("NOT_FOUND", "That run does not exist.")
    names = {u.id: u.login_id for u in (await db.scalars(select(User).where(User.id.in_([x for x in (r.requested_by, r.approved_by) if x])))).all()}
    pdf = rt.certificate(r, names.get(r.approved_by), names.get(r.requested_by))
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename=destruction-certificate-{r.id[:8]}.pdf"})


# ---- privacy requests ----------------------------------------------------------------------------------------------
class OpenIn(BaseModel):
    kind: str
    subject_type: str
    subject_ref: str
    jurisdiction: str = "US"
    details: str | None = None


@router.get("/sam/privacy")
async def list_privacy(ctx: Ctx = Depends(require_bo("bo.privacy.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [pv.view(r) for r in (await db.scalars(select(PrivacyRequest).order_by(PrivacyRequest.due_at))).all()], "sla_days": pv.SLA_DAYS}


@router.post("/sam/privacy")
async def open_(body: OpenIn, ctx: Ctx = Depends(require_bo("bo.privacy.act")), db: AsyncSession = Depends(get_db, scope="function")):
    return pv.view(await pv.open_request(db, ctx, body.kind, body.subject_type, body.subject_ref, body.jurisdiction, body.details))


class StepIn(BaseModel):
    method: str = ""
    corrections: dict | None = None


@router.post("/sam/privacy/{rid}/{step}")
async def step(rid: str, step: str, body: StepIn, ctx: Ctx = Depends(require_bo("bo.privacy.act")), db: AsyncSession = Depends(get_db, scope="function")):
    if step == "verify":
        r = await pv.verify(db, ctx, rid, body.method)
    elif step == "discover":
        r = await pv.discover(db, ctx, rid)
    elif step == "review":
        r = await pv.review(db, ctx, rid)
    elif step == "fulfil":
        r = await pv.fulfil(db, ctx, rid, body.corrections)
    elif step == "respond":
        r = await pv.respond(db, ctx, rid)
    elif step == "close":
        r = await pv.close(db, ctx, rid)
    else:
        raise AppError("NOT_FOUND", "Use verify, discover, review, fulfil, respond or close.")
    return pv.view(r)


@router.get("/sam/privacy/{rid}")
async def one(rid: str, ctx: Ctx = Depends(require_bo("bo.privacy.view")), db: AsyncSession = Depends(get_db_read)):
    r = await db.get(PrivacyRequest, rid)
    if r is None:
        raise AppError("NOT_FOUND", "That privacy request does not exist.")
    return pv.view(r)
