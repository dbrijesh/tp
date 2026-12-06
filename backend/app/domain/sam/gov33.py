"""Configuration governance and feature flags (SPEC_BANK_ADMIN 6.3): compare, rollback, promotion between environments, the flag service, staged rollouts, the kill switch and the change calendar."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.config import settings
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.flags import service as fl
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.models.gov33 import ConfigEvent, FlagEval, FlagEvent, FlagState
from app.policy import configcore

router = APIRouter(tags=["governance"])
HIGH_RISK = {"policy", "retention", "param", "price_plan", "flag"}  # a rollback of these needs a second person


# ---- feature flags -------------------------------------------------------------------------------------------------
@router.get("/flags/evaluate")
async def evaluate(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    """What every flag says for the signed-in person. The portal reads this once and `useFlag` looks the answer up."""
    return {"flags": await fl.evaluate_all(db, ctx)}


@router.get("/sam/flags")
async def flags(ctx: Ctx = Depends(require_bo("bo.flags.view")), db: AsyncSession = Depends(get_db_read)):
    defs, st = await fl.definitions(db), await fl.states(db)
    seen = {r.key: r.n for r in (await db.scalars(select(FlagEval))).all()}
    stale = {x["key"]: x["why"] for x in await fl.stale(db)}
    out = []
    for k, d in sorted(defs.items()):
        s = st.get(k)
        out.append({"stages": [], **d, "seed": k in fl.seed(), "killed": bool(s and s.killed), "killed_reason": s.killed_reason if s else None, "stage": s.stage if s else -1, "paused": bool(s and s.paused), "paused_reason": s.paused_reason if s else None,
                    "stale": stale.get(k, []), "evaluations": seen.get(k, 0)})
    return {"items": out, "measures": list(fl.MEASURES), "targets": list(fl.TARGETS)}


@router.get("/sam/flags/pending")
async def pending_flags(ctx: Ctx = Depends(require_bo("bo.flags.view")), db: AsyncSession = Depends(get_db_read)):
    """New or changed flags that are not active yet: drafts, flags in review and approved ones waiting to be switched on."""
    rows = (await db.execute(select(ConfigObject.key, ConfigVersion).join(ConfigVersion, ConfigVersion.object_id == ConfigObject.id)
                             .where(ConfigObject.kind == fl.KIND, ConfigVersion.state.in_(("draft", "in_review", "approved"))).order_by(ConfigVersion.created_at.desc()).limit(50))).all()
    return {"items": [{"key": k, "version": v.n, "state": v.state, "maker_id": v.maker_id, "comment": v.comment, "owner": (v.body_json or {}).get("owner"), "expires_on": (v.body_json or {}).get("expires_on"),
                       "description": (v.body_json or {}).get("description"), "default": (v.body_json or {}).get("default"), "at": v.created_at.isoformat()} for k, v in rows], "me": ctx.user_id}


@router.get("/sam/flags/stale")
async def stale(ctx: Ctx = Depends(require_bo("bo.flags.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": await fl.stale(db)}


@router.get("/sam/flags/events")
async def flag_events(key: str | None = None, ctx: Ctx = Depends(require_bo("bo.flags.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(FlagEvent).order_by(FlagEvent.at.desc()).limit(100)
    if key:
        q = q.where(FlagEvent.key == key)
    return {"items": [{"key": e.key, "action": e.action, "reason": e.reason, "detail": e.detail_json, "at": e.at.isoformat()} for e in (await db.scalars(q)).all()]}


class FlagIn(BaseModel):
    definition: dict
    comment: str | None = None


@router.post("/sam/flags")
async def propose_flag(body: FlagIn, ctx: Ctx = Depends(require_bo("bo.flags.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    d = fl.validate(dict(body.definition))
    v = await configcore.propose(db, ctx, fl.KIND, d["key"], d, body.comment, name=d["key"])
    return {"key": d["key"], "version": v.n, "state": v.state}


@router.post("/sam/flags/{key}/versions/{n}/{step}")
async def flag_step(key: str, n: int, step: str, ctx: Ctx = Depends(require_bo("bo.flags.view")), db: AsyncSession = Depends(get_db, scope="function")):
    if step == "submit":
        if not ctx.has("bo.flags.edit"):
            raise AppError("FORBIDDEN", "You do not have the right to change flags.")
        v = await configcore.submit(db, ctx, fl.KIND, key, n)
    elif step in ("approve", "activate"):
        if not ctx.has("bo.flags.approve"):
            raise AppError("FORBIDDEN", "You do not have the right to approve flag changes.")
        v = await (configcore.approve if step == "approve" else configcore.activate)(db, ctx, fl.KIND, key, n)
        if step == "activate":
            fl.refresh()
    else:
        raise AppError("NOT_FOUND", "Use submit, approve or activate.")
    return {"state": v.state}


class ReasonIn(BaseModel):
    reason: str = ""


@router.post("/sam/flags/{key}/kill")
async def kill(key: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.flags.kill")), db: AsyncSession = Depends(get_db, scope="function")):
    st = await fl.kill(db, ctx, key, body.reason)
    return {"killed": st.killed}


@router.post("/sam/flags/{key}/restore")
async def restore(key: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.flags.kill")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"killed": (await fl.restore(db, ctx, key, body.reason)).killed}


@router.post("/sam/flags/{key}/rollout/{action}")
async def rollout(key: str, action: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.flags.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if action == "start":
        st = await fl.start_rollout(db, ctx, key)
    elif action == "pause":
        st = await fl.pause(db, ctx, key, body.reason or "Paused by hand")
    elif action == "resume":
        st = await fl.resume(db, ctx, key)
    else:
        raise AppError("NOT_FOUND", "Use start, pause or resume.")
    fl.refresh()
    return {"stage": st.stage, "paused": st.paused}


@router.post("/sam/flags/rollouts/advance")
async def advance(ctx: Ctx = Depends(require_bo("bo.flags.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await fl.advance(db, ctx)


# ---- compare and rollback ------------------------------------------------------------------------------------------
@router.get("/sam/governance/objects")
async def objects(kind: str | None = None, ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(ConfigObject).order_by(ConfigObject.kind, ConfigObject.key)
    if kind:
        q = q.where(ConfigObject.kind == kind)
    out = []
    for o in (await db.scalars(q)).all():
        vs = await configcore.versions(db, o.kind, o.key)
        act = next((v for v in vs if v.state == "active"), None)
        out.append({"kind": o.kind, "key": o.key, "versions": len(vs), "active": act.n if act else None, "latest": vs[0].n if vs else None, "high_risk": o.kind in HIGH_RISK})
    return {"items": out}


async def _body(db: AsyncSession, kind: str, key: str, n: int) -> dict:
    return (await configcore._get_version(db, kind, key, n))[1].body_json


@router.get("/sam/governance/{kind}/{key}/compare")
async def compare(kind: str, key: str, a: int, b: int, ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    """SAM-276: two versions of one object, with the changed fields and a one-line summary."""
    ch = configcore.diff(await _body(db, kind, key, a), await _body(db, kind, key, b))
    return {"a": a, "b": b, "changes": ch, "summary": configcore.summarise(ch)}


@router.get("/sam/governance/{kind}/{key}/as-of")
async def as_of(kind: str, key: str, at: str, ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    """SAM-305: the body that was active on a date."""
    try:
        when = datetime.fromisoformat(at if "T" in at else at + "T23:59:59+00:00")
    except ValueError as e:
        raise AppError("VALIDATION_ERROR", "Write the date like 2026-09-30.") from e
    return {"at": at, "body": await configcore.get(db, kind, key, when)}


async def _rollback_preview(db: AsyncSession, kind: str, key: str) -> dict:
    vs = await configcore.versions(db, kind, key)
    cur = next((v for v in vs if v.state == "active"), None)
    prev = next((v for v in vs if cur and v.n < cur.n and v.state in ("superseded", "rolled_back")), None)
    if cur is None or prev is None:
        raise AppError("NOT_FOUND", "There is no earlier version to go back to.")
    ch = configcore.diff(cur.body_json, prev.body_json)
    return {"kind": kind, "key": key, "from": cur.n, "to": prev.n, "changes": ch, "summary": configcore.summarise(ch), "needs_checker": kind in HIGH_RISK}


@router.get("/sam/governance/{kind}/{key}/rollback-preview")
async def rollback_preview(kind: str, key: str, ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    return await _rollback_preview(db, kind, key)


class RbIn(BaseModel):
    reason: str
    items: list[dict] | None = None  # a change set: [{kind, key}]


async def _rollback_one(db: AsyncSession, ctx: Ctx, kind: str, key: str, reason: str, pending: bool) -> dict:
    pv = await _rollback_preview(db, kind, key)
    if pending:
        db.add(ConfigEvent(action="rollback_pending", kind=kind, key=key, summary=pv["summary"][:400], detail_json=pv, reason=reason, actor_id=ctx.user_id))
        await audit(db, ctx, "config.rollback_requested", "config_object", key, after={"kind": kind, "to": pv["to"]}, reason=reason)
        return {**pv, "status": "waiting for a checker"}
    await configcore.rollback(db, ctx, kind, key, reason)
    db.add(ConfigEvent(action="rollback", kind=kind, key=key, summary=pv["summary"][:400], detail_json=pv, reason=reason, actor_id=ctx.user_id))
    return {**pv, "status": "rolled back"}


@router.post("/sam/governance/{kind}/{key}/rollback")
async def rollback(kind: str, key: str, body: RbIn, ctx: Ctx = Depends(require_bo("bo.govern.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-277: the impact preview is part of the answer. A high-risk kind waits for a second person."""
    if len(body.reason.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why you are rolling this back.")
    r = await _rollback_one(db, ctx, kind, key, body.reason, kind in HIGH_RISK)
    if r["status"] == "rolled back":
        fl.refresh()
    return r


@router.post("/sam/governance/change-set/rollback")
async def rollback_set(body: RbIn, ctx: Ctx = Depends(require_bo("bo.govern.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-277: a whole change set goes back together, or none of it does."""
    if len(body.reason.strip()) < 5 or not body.items:
        raise AppError("VALIDATION_ERROR", "List the objects and say why you are rolling them back.")
    for i in body.items:  # preview all first, so one that cannot go back stops the lot
        await _rollback_preview(db, i["kind"], i["key"])
    out = [await _rollback_one(db, ctx, i["kind"], i["key"], body.reason, i["kind"] in HIGH_RISK) for i in body.items]
    fl.refresh()
    return {"items": out}


@router.get("/sam/governance/rollback-requests")
async def rollback_requests(ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(ConfigEvent).where(ConfigEvent.action == "rollback_pending").order_by(ConfigEvent.at.desc()))).all()
    return {"items": [{"id": r.id, "kind": r.kind, "key": r.key, "summary": r.summary, "reason": r.reason, "at": r.at.isoformat(), "mine": r.actor_id == ctx.user_id} for r in rows]}


@router.post("/sam/governance/rollback-requests/{rid}/approve")
async def rollback_approve(rid: str, ctx: Ctx = Depends(require_bo("bo.govern.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    e = await db.get(ConfigEvent, rid)
    if e is None or e.action != "rollback_pending":
        raise AppError("NOT_FOUND", "There is no waiting rollback with that id.")
    if e.actor_id == ctx.user_id:
        raise AppError("FORBIDDEN", "You asked for this rollback, so someone else has to approve it.")
    await configcore.rollback(db, ctx, e.kind, e.key, e.reason or "Approved rollback")
    e.action = "rollback"
    fl.refresh()
    return {"status": "rolled back"}


# ---- promotion between environments (SAM-278) ------------------------------------------------------------------------
def _sign(items: list[dict], env: str) -> str:
    return hmac.new(settings.secret_key.encode(), json.dumps({"env": env, "items": items}, sort_keys=True, default=str).encode(), hashlib.sha256).hexdigest()


class ItemsIn(BaseModel):
    items: list[dict]


@router.post("/sam/governance/promotion/export")
async def export(body: ItemsIn, ctx: Ctx = Depends(require_bo("bo.govern.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    items = []
    for i in body.items:
        b = await configcore.get(db, i["kind"], i["key"])
        if b is None:
            raise AppError("NOT_FOUND", f"{i['kind']} {i['key']} has no active version to export.")
        items.append({"kind": i["kind"], "key": i["key"], "body": b})
    env = settings.env
    db.add(ConfigEvent(action="export", env=env, items=len(items), summary=", ".join(f"{i['kind']}:{i['key']}" for i in items)[:400], actor_id=ctx.user_id))
    await audit(db, ctx, "config.change_set_exported", "change_set", env, after={"items": len(items)}, reason="Exported for promotion")
    return {"env": env, "items": items, "signature": _sign(items, env)}


class BundleIn(BaseModel):
    bundle: dict
    target_env: str = "uat"


async def _inspect(db: AsyncSession, b: dict) -> dict:
    ok = hmac.compare_digest(str(b.get("signature") or ""), _sign(b.get("items") or [], b.get("env") or ""))
    rows = []
    for i in b.get("items") or []:
        cur = await configcore.get(db, i["kind"], i["key"])
        ch = configcore.diff(cur or {}, i["body"])
        rows.append({"kind": i["kind"], "key": i["key"], "status": "new" if cur is None else ("same" if not ch else "changed"), "summary": configcore.summarise(ch) if cur is not None else "New object.", "changes": ch})
    return {"signature_ok": ok, "from_env": b.get("env"), "items": rows}


@router.post("/sam/governance/promotion/preview")
async def promo_preview(body: BundleIn, ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    """The signature check and the drift report: what would be new, what differs from what is active here, and what is the same."""
    return await _inspect(db, body.bundle)


@router.post("/sam/governance/promotion/import")
async def promo_import(body: BundleIn, ctx: Ctx = Depends(require_bo("bo.govern.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Import creates drafts. Each still goes through review and approval here, so a promotion never skips the checker."""
    r = await _inspect(db, body.bundle)
    if not r["signature_ok"]:
        raise AppError("VALIDATION_ERROR", "The signature does not match, so this change set was altered or came from somewhere else. Nothing was imported.")
    made = []
    src = {(i["kind"], i["key"]): i["body"] for i in body.bundle["items"]}
    for row in r["items"]:
        if row["status"] == "same":
            continue
        v = await configcore.propose(db, ctx, row["kind"], row["key"], src[(row["kind"], row["key"])], f"Promoted from {r['from_env']}")
        made.append({"kind": row["kind"], "key": row["key"], "version": v.n})
    db.add(ConfigEvent(action="import", env=body.target_env, items=len(made), summary=f"From {r['from_env']}: {len(made)} drafts", detail_json={"drafts": made}, actor_id=ctx.user_id))
    await audit(db, ctx, "config.change_set_imported", "change_set", body.target_env, after={"drafts": len(made), "from": r["from_env"]}, reason="Imported for promotion")
    return {"drafts": made, "skipped_same": sum(1 for x in r["items"] if x["status"] == "same")}


@router.get("/sam/governance/history")
async def history(ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(ConfigEvent).order_by(ConfigEvent.at.desc()).limit(100))).all()
    return {"items": [{"id": r.id, "action": r.action, "kind": r.kind, "key": r.key, "env": r.env, "items": r.items, "summary": r.summary, "reason": r.reason, "at": r.at.isoformat()} for r in rows]}


# ---- change calendar (SAM-283) --------------------------------------------------------------------------------------
@router.get("/sam/governance/calendar")
async def calendar(days: int = Query(60, ge=1, le=365), ctx: Ctx = Depends(require_bo("bo.govern.view")), db: AsyncSession = Depends(get_db_read)):
    out = []
    for v in (await db.scalars(select(ConfigVersion).where(ConfigVersion.state == "scheduled"))).all():
        o = await db.get(ConfigObject, v.object_id)
        out.append({"at": v.effective_at.isoformat(), "what": f"{o.kind} {o.key} version {v.n} goes live", "type": "config"})
    defs = await fl.definitions(db)
    for st in (await db.scalars(select(FlagState).where(FlagState.stage >= 0, FlagState.paused.is_(False)))).all():
        d = defs.get(st.key)
        if d and st.stage < len(d.get("stages") or []) and st.stage_since:
            from datetime import timedelta

            out.append({"at": (st.stage_since + timedelta(hours=int(d["stages"][st.stage].get("hold_hours", 24)))).isoformat(), "what": f"Flag {st.key}: next stage after {d['stages'][st.stage]['name']}", "type": "flag"})
    return {"items": sorted(out, key=lambda x: x["at"])}
