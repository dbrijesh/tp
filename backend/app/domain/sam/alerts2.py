"""Alerts and notifications framework (SPEC_BANK_ADMIN 6.4). Clients choose channels, quiet hours and digests for the optional alerts and the channel (never the on/off) for mandatory ones.
Staff edit definitions through the config core (maker, checker), preview the effect on the last 30 days, and see delivery results."""
from __future__ import annotations

from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts import service as al
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.models.alerts2 import AlertAttempt, AlertEvent, AlertPreference
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.policy import configcore

router = APIRouter(tags=["alerts2"])
DIGESTS = ("none", "hourly", "daily")


def _hhmm(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    try:
        h, m = v.split(":")
        assert 0 <= int(h) < 24 and 0 <= int(m) < 60 and len(m) == 2
    except Exception:
        raise AppError("VALIDATION_ERROR", "Use a time like 22:00.") from None
    return f"{int(h):02d}:{m}"


# ---- the client's own choices -------------------------------------------------------------------------------------
@router.get("/alerts2/catalog")
async def catalog(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    defs = await al.definitions(db)
    prefs = {p.alert_key: p for p in (await db.scalars(select(AlertPreference).where(AlertPreference.user_id == ctx.user_id))).all()}
    out = []
    for d in sorted(defs.values(), key=lambda d: (d.get("category", ""), d["name"])):
        if not (d.get("mandatory") or d.get("subscribable")):
            continue
        p = prefs.get(d["key"])
        out.append({"key": d["key"], "name": d["name"], "category": d.get("category"), "severity": d.get("severity"), "mandatory": bool(d.get("mandatory")), "params": d.get("params") or {}, "default_channels": d.get("default_channels"),
                    "enabled": True if d.get("mandatory") else bool(p and p.enabled), "channels": (p.channels_json if p and p.channels_json else None), "digest": p.digest if p else None, "my_params": p.params_json if p else {}})
    return {"items": out, "channels": list(al.CHANNELS)}


@router.get("/alerts2/preferences")
async def my_prefs(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    d = await db.scalar(select(AlertPreference).where(AlertPreference.user_id == ctx.user_id, AlertPreference.alert_key == "*"))
    return {"defaults": {"channels": d.channels_json if d and d.channels_json else ["in_app", "email"], "digest": d.digest if d else "none", "quiet_start": d.quiet_start if d else None, "quiet_end": d.quiet_end if d else None, "tz": d.tz if d else "America/New_York"}}


class PrefIn(BaseModel):
    enabled: bool = True
    channels: list[str] | None = None
    params: dict = Field(default_factory=dict)
    digest: str | None = None
    quiet_start: str | None = None
    quiet_end: str | None = None
    tz: str | None = None


@router.put("/alerts2/preferences/{key}")
async def set_pref(key: str, body: PrefIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    defs = await al.definitions(db)
    if key not in ("*", "marketing"):  # `marketing` is the user's opt-out of offers and nudges; service and regulatory notices are not affected
        d = defs.get(key)
        if d is None or not (d.get("mandatory") or d.get("subscribable")):
            raise AppError("NOT_FOUND", "That alert is not one you can choose.")
        if d.get("mandatory") and not body.enabled:
            raise AppError("VALIDATION_ERROR", f"{d['name']} is required by the bank and cannot be switched off. You can choose how you receive it.")
        if d.get("mandatory") and body.digest in ("hourly", "daily"):
            raise AppError("VALIDATION_ERROR", f"{d['name']} is sent at once and cannot go into a digest.")
    if body.channels is not None and (not body.channels or any(c not in al.CHANNELS for c in body.channels)):
        raise AppError("VALIDATION_ERROR", f"Choose from: {', '.join(al.CHANNELS)}.")
    if body.digest is not None and body.digest not in DIGESTS:
        raise AppError("VALIDATION_ERROR", "A digest is none, hourly or daily.")
    if body.tz:
        try:
            ZoneInfo(body.tz)
        except Exception:
            raise AppError("VALIDATION_ERROR", "That time zone is not known. Use a name like America/Chicago.") from None
    qs, qe = _hhmm(body.quiet_start), _hhmm(body.quiet_end)
    if bool(qs) != bool(qe):
        raise AppError("VALIDATION_ERROR", "Give both a start and an end for quiet hours.")
    p = await db.scalar(select(AlertPreference).where(AlertPreference.user_id == ctx.user_id, AlertPreference.alert_key == key))
    if p is None:
        p = AlertPreference(user_id=ctx.user_id, alert_key=key)
        db.add(p)
    p.enabled, p.channels_json, p.params_json = body.enabled, body.channels, body.params
    p.digest = None if body.digest == "none" else body.digest
    p.quiet_start, p.quiet_end, p.tz = qs, qe, body.tz
    await audit(db, ctx, "alert.preference_set", "alert_preference", f"{ctx.user_id}:{key}", after={"key": key, "enabled": body.enabled, "channels": body.channels, "digest": body.digest}, reason="Own alert choice")
    return {"ok": True}


@router.get("/alerts2/history")
async def my_history(limit: int = Query(50, le=200), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(AlertEvent).where(AlertEvent.user_id == ctx.user_id).order_by(AlertEvent.last_at.desc()).limit(limit))).all()
    att = {}
    for a in (await db.scalars(select(AlertAttempt).where(AlertAttempt.alert_event_id.in_([r.id for r in rows] or ["-"])).order_by(AlertAttempt.at))).all():
        att.setdefault(a.alert_event_id, []).append({"channel": a.channel, "attempt": a.attempt, "status": a.status, "error": a.error, "at": a.at.isoformat(), "fallback_of": a.fallback_of})
    return {"items": [{"id": r.id, "key": r.definition_key, "title": r.title, "count": r.count, "status": r.status, "severity": r.severity, "mandatory": r.mandatory, "at": r.last_at.isoformat(), "attempts": att.get(r.id, [])} for r in rows]}


# ---- definitions (SAM-285, 293) -----------------------------------------------------------------------------------
class DefIn(BaseModel):
    definition: dict
    comment: str | None = None


class PreviewIn(BaseModel):
    definition: dict
    days: int = 30


@router.get("/sam/alerts/definitions")
async def definitions(ctx: Ctx = Depends(require_bo("bo.alerts.view")), db: AsyncSession = Depends(get_db_read)):
    defs = await al.definitions(db)
    vers: dict[str, list[dict]] = {}
    for o in (await db.scalars(select(ConfigObject).where(ConfigObject.kind == al.KIND))).all():
        vers[o.key] = [{"n": v.n, "state": v.state, "maker_id": v.maker_id} for v in (await db.scalars(select(ConfigVersion).where(ConfigVersion.object_id == o.id).order_by(ConfigVersion.n.desc()))).all()]
    return {"items": [{**d, "seed": d["key"] in al.seed_catalog(), "versions": vers.get(d["key"], [])} for d in sorted(defs.values(), key=lambda d: (d.get("category", ""), d["key"]))]}


@router.post("/sam/alerts/definitions/preview")
async def preview(body: PreviewIn, ctx: Ctx = Depends(require_bo("bo.alerts.view")), db: AsyncSession = Depends(get_db_read)):
    return await al.preview(db, body.definition, max(1, min(body.days, 90)))


@router.post("/sam/alerts/definitions")
async def propose(body: DefIn, ctx: Ctx = Depends(require_bo("bo.alerts.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    d = al.validate_definition(dict(body.definition))
    seed = al.seed_catalog().get(d["key"])
    if seed and seed.get("mandatory") and not d.get("mandatory"):
        raise AppError("VALIDATION_ERROR", "A bank-mandated alert cannot be made optional.")
    v = await configcore.propose(db, ctx, al.KIND, d["key"], d, body.comment, name=d["name"])
    pv = await al.preview(db, d)
    return {"key": d["key"], "version": v.n, "state": v.state, "preview": {k: pv[k] for k in ("days", "events_matched", "alerts", "recipients")}}


@router.post("/sam/alerts/definitions/{key}/{n}/submit")
async def submit(key: str, n: int, ctx: Ctx = Depends(require_bo("bo.alerts.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"state": (await configcore.submit(db, ctx, al.KIND, key, n)).state}


class ReasonIn(BaseModel):
    reason: str | None = None


@router.post("/sam/alerts/definitions/{key}/{n}/approve")
async def approve(key: str, n: int, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.alerts.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"state": (await configcore.approve(db, ctx, al.KIND, key, n, body.reason)).state}


@router.post("/sam/alerts/definitions/{key}/{n}/activate")
async def activate(key: str, n: int, ctx: Ctx = Depends(require_bo("bo.alerts.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"state": (await configcore.activate(db, ctx, al.KIND, key, n)).state}


# ---- running and watching ----------------------------------------------------------------------------------------
@router.post("/sam/alerts/process")
async def process(ctx: Ctx = Depends(require_bo("bo.alerts.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return await al.process(db)


class FailIn(BaseModel):
    channel: str
    count: int = 1


@router.post("/sam/alerts/simulate-failure")
async def simulate_failure(body: FailIn, ctx: Ctx = Depends(require_bo("bo.dev.simulator"))):
    if body.channel not in al.CHANNELS:
        raise AppError("VALIDATION_ERROR", f"Choose from: {', '.join(al.CHANNELS)}.")
    al.SIM_FAILS[body.channel] = max(0, min(body.count, 10))
    return {"channel": body.channel, "will_fail": al.SIM_FAILS[body.channel]}


@router.get("/sam/alerts/stats")
async def stats(ctx: Ctx = Depends(require_bo("bo.alerts.view")), db: AsyncSession = Depends(get_db_read)):
    by_def = (await db.execute(select(AlertEvent.definition_key, func.count(), func.sum(AlertEvent.count)).where(AlertEvent.status != "opted_out").group_by(AlertEvent.definition_key))).all()
    opt = dict((await db.execute(select(AlertEvent.definition_key, func.count()).where(AlertEvent.status == "opted_out").group_by(AlertEvent.definition_key))).all())
    att = (await db.execute(select(AlertAttempt.channel, AlertAttempt.status, func.count()).group_by(AlertAttempt.channel, AlertAttempt.status))).all()
    ch: dict[str, dict] = {}
    for c, st, n in att:
        ch.setdefault(c, {"delivered": 0, "failed": 0, "retry": 0})[st] = n
    return {"by_alert": [{"key": k, "alerts": n, "events_merged": int(m or 0) - n, "opt_outs": opt.get(k, 0)} for k, n, m in by_def],
            "by_channel": [{"channel": c, **v, "success_rate": round(v["delivered"] / max(v["delivered"] + v["failed"], 1), 4)} for c, v in sorted(ch.items())]}
