"""SAM foundations API (SPEC_BANK_ADMIN section 12, phase 26): events and timelines, search, risk scorers, policies, versioned configuration, audit verify and seals.
Every endpoint declares its permission. Reads use a read-only session; anything that records a change goes through the audit chain (which also publishes the business event)."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.events import chain, port, search as sidx
from app.models.bank_admin import AuditSeal, BizEvent, ConfigVersion, ModelInventory, Policy, PolicyDecision, PolicyVersion
from app.models.identity import Company
from app.models.payments import Payment
from app.policy import configcore, core, facts as pfacts, store
from app.risk import port as risk

router = APIRouter(tags=["sam-foundations"])


def staff_scope(ctx: Ctx) -> list[str] | None:
    """SAM-128: the companies this staff member may see; None means all. Phase 28 adds attribute-based scopes (region, segment) here, so every caller already goes through one place."""
    return getattr(ctx, "staff_company_scope", None) or getattr(getattr(ctx, "ent", None), "company_scope", None)


def _parse_dt(v: str | None, end: bool = False) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date or time like 2026-12-01 or 2026-12-01T09:30:00.") from None
    if len(v) == 10 and end:
        d += timedelta(days=1)
    return d


def _event_dict(e: BizEvent) -> dict:
    return {"id": e.id, "occurred_at": e.occurred_at.isoformat(), "type": e.type, "family": e.type.partition(".")[0], "actor_type": e.actor_type, "actor_id": e.actor_id, "on_behalf_of": e.on_behalf_of,
            "company_id": e.company_id, "subject_type": e.subject_type, "subject_id": e.subject_id, "channel": e.channel, "session_id": e.session_id, "ip": e.ip, "risk_score": e.risk_score,
            "source": e.source, "payload": e.payload_json, "sensitivity": port.sensitivity_of(e.type)}


# ===================================================================== events, timeline, stream (SAM-122..126, 155..157)
@router.get("/sam/events")
async def events(company: str | None = None, type: str | None = None, actor: str | None = None, subject_id: str | None = None, date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
                 before: str | None = None, limit: int = Query(50, le=500), ctx: Ctx = Depends(require_bo("bo.events.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(BizEvent)
    sc = staff_scope(ctx)
    if sc is not None:
        q = q.where(BizEvent.company_id.in_(sc))
    for col, v in ((BizEvent.company_id, company), (BizEvent.actor_id, actor), (BizEvent.subject_id, subject_id)):
        if v:
            q = q.where(col == v)
    if type:
        q = q.where(BizEvent.type.like(type.replace("*", "%") if "*" in type else f"{type}%"))
    if (a := _parse_dt(date_from)):
        q = q.where(BizEvent.occurred_at >= a)
    if (b := _parse_dt(date_to, True)):
        q = q.where(BizEvent.occurred_at < b)
    if before and (c := _parse_dt(before)):
        q = q.where(BizEvent.occurred_at < c)
    rows = (await db.scalars(q.order_by(BizEvent.occurred_at.desc(), BizEvent.id.desc()).limit(limit + 1))).all()
    more = len(rows) > limit
    return {"items": [_event_dict(e) for e in rows[:limit]], "next_before": rows[limit - 1].occurred_at.isoformat() if more else None}


@router.get("/sam/events/stream")
async def stream(types: str | None = None, company: str | None = None, ctx: Ctx = Depends(require_bo("bo.events.view"))):
    """SAM-126: server-sent events. Replays the most recent matching events, then pushes new ones as they commit. Used by Live Sessions, Flow Monitor and Home tiles."""
    prefixes = [t.strip().rstrip("*") for t in (types or "").split(",") if t.strip()]
    sc = staff_scope(ctx)

    def wanted(b: dict) -> bool:
        return (not prefixes or any(b["type"].startswith(p) for p in prefixes)) and (not company or b["company_id"] == company) and (sc is None or b["company_id"] in sc)

    async def gen():
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        port.LIVE.add(q)
        try:
            for b in [x for x in list(port.RECENT)[-50:] if wanted(x)]:
                yield f"data: {json.dumps(b)}\n\n"
            idle = 0
            while True:
                try:
                    b = await asyncio.wait_for(q.get(), timeout=15)
                    idle = 0
                    if wanted(b):
                        yield f"data: {json.dumps(b)}\n\n"
                except asyncio.TimeoutError:
                    idle += 1
                    yield ": keep-alive\n\n"
                    if idle > 240:  # an hour of silence: let the client reconnect
                        return
        finally:
            port.LIVE.discard(q)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/sam/companies/{cid}/timeline")
async def timeline(cid: str, family: str | None = None, before: str | None = None, limit: int = Query(50, le=200), include_all: bool = False,
                   ctx: Ctx = Depends(require_bo("bo.events.view")), db: AsyncSession = Depends(get_db_read)):
    """SAM-155: the company timeline, newest first. Only families flagged `timeline` in the catalogue show unless include_all is set."""
    sc = staff_scope(ctx)
    if sc is not None and cid not in sc:
        raise AppError("NOT_FOUND", "Company not found.")
    if await db.get(Company, cid) is None:
        raise AppError("NOT_FOUND", "Company not found.")
    q = select(BizEvent).where(BizEvent.company_id == cid)
    fams = [family] if family else port.timeline_families()
    if not include_all or family:
        q = q.where(or_(*[BizEvent.type.like(f"{f}.%") for f in fams]))
    if before and (c := _parse_dt(before)):
        q = q.where(BizEvent.occurred_at < c)
    rows = (await db.scalars(q.order_by(BizEvent.occurred_at.desc(), BizEvent.id.desc()).limit(limit + 1))).all()
    return {"company_id": cid, "families": sorted(port.catalog()), "items": [_event_dict(e) for e in rows[:limit]], "next_before": rows[limit - 1].occurred_at.isoformat() if len(rows) > limit else None}


@router.get("/sam/event-catalogue")
async def event_catalogue(ctx: Ctx = Depends(require_bo("bo.events.view"))):
    return {"families": [{"family": f, **s} for f, s in port.catalog().items()]}


# ===================================================================== search (SAM-127..129, 155)
@router.get("/sam/search")
async def search(q: str = Query(min_length=2, max_length=120), types: str | None = None, limit: int = Query(25, le=100), ctx: Ctx = Depends(require_bo("bo.search.use")), db: AsyncSession = Depends(get_db_read)):
    t0 = datetime.now()
    res = await sidx.search(db, q, types=[x for x in (types or "").split(",") if x] or None, scope_company_ids=staff_scope(ctx), limit=limit)
    return {"query": q, "items": res, "ms": int((datetime.now() - t0).total_seconds() * 1000)}


class NLSearch(BaseModel):
    text: str = Field(min_length=2, max_length=300)


NL_STATUS = {"rejected": ["REJECTED_BY_BANK", "REJECTED_BY_APPROVER", "FORMAT_REJECTED"], "returned": ["RETURNED"], "held": ["ON_HOLD"], "pending": ["PENDING_APPROVAL"], "failed": ["REJECTED_BY_BANK", "FORMAT_REJECTED"]}


@router.post("/sam/search/nl")
async def search_nl(body: NLSearch, ctx: Ctx = Depends(require_bo("bo.search.use")), db: AsyncSession = Depends(get_db_read)):
    """Natural-language search with no model call: it recognises a few phrases (payment status, amount over N, 'last N days', a segment), shows what it understood, and runs the normal search for the rest.
    The parsed filters are returned so the screen can show them as chips and the user can correct them."""
    t = body.text.lower()
    filt: dict = {}
    for w, sts in NL_STATUS.items():
        if re.search(rf"\b{w}\b", t):
            filt["statuses"] = sts
    if m := re.search(r"(?:over|above|more than|greater than)\s*\$?([\d,]+(?:\.\d+)?)\s*(k|m)?", t):
        n = float(m.group(1).replace(",", "")) * {"k": 1_000, "m": 1_000_000}.get((m.group(2) or ""), 1)
        filt["min_amount"] = int(n)
    if m := re.search(r"(?:last|past)\s+(\d{1,3})\s+days?", t):
        filt["days"] = int(m.group(1))
    if "yesterday" in t:
        filt["days"] = 2
    for seg in ("corporate", "mid_market", "small_business", "public", "healthcare"):
        if seg.replace("_", " ") in t:
            filt["segment"] = seg
    sc = staff_scope(ctx)
    items: list[dict] = []
    if "statuses" in filt or "min_amount" in filt:
        q = select(Payment)
        if sc is not None:
            q = q.where(Payment.company_id.in_(sc))
        if "statuses" in filt:
            q = q.where(Payment.status.in_(filt["statuses"]))
        if "min_amount" in filt:
            q = q.where(Payment.amount >= filt["min_amount"])
        if "days" in filt:
            q = q.where(Payment.created_at >= utcnow() - timedelta(days=filt["days"]))
        for p in (await db.scalars(q.order_by(Payment.created_at.desc()).limit(25))).all():
            items.append({"entity_type": "payment", "entity_id": p.id, "company_id": p.company_id, "title": f"{p.reference} {p.payee_name or ''}".strip(), "body": f"{p.status} {p.amount} {p.currency}", "score": 100})
    elif "segment" in filt:
        q = select(Company).where(Company.segment == filt["segment"]).limit(25)
        items = [{"entity_type": "company", "entity_id": c.id, "company_id": c.id, "title": c.name, "body": c.segment, "score": 100} for c in (await db.scalars(q)).all() if sc is None or c.id in sc]
    else:
        items = await sidx.search(db, body.text, scope_company_ids=sc)
    return {"understood": filt, "items": items}


# ===================================================================== risk scorers (SAM-130..132)
@router.get("/sam/risk/scorers")
async def scorers(ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    inv = {(m.key, m.version): m for m in (await db.scalars(select(ModelInventory).where(ModelInventory.kind == "scorer"))).all()}
    return {"items": [{"scorer": n, "version": d["version"], "purpose": d.get("purpose"), "bands": d["bands"], "features": d["features"], "registered": (n, d["version"]) in inv,
                       "validated_on": inv[(n, d["version"])].validated_on if (n, d["version"]) in inv else None} for n, d in risk.registry().items()]}


class ScoreIn(BaseModel):
    scorer: str
    facts: dict


@router.post("/sam/risk/score")
async def score(body: ScoreIn, ctx: Ctx = Depends(require_bo("bo.policy.view"))):
    """Try a scorer with facts you type in (a dry run: nothing is stored). Useful when authoring a policy that reads a score."""
    if body.scorer not in risk.registry():
        raise AppError("NOT_FOUND", "There is no scorer with that name.")
    return risk.score(body.scorer, body.facts)


# ===================================================================== policies (SAM-133..136, ENT-34)
class PolicyIn(BaseModel):
    kind: str
    key: str = Field(pattern=r"^[a-z][a-z0-9_.]{2,62}$")
    name: str = Field(min_length=3, max_length=160)
    description: str | None = None
    body: dict
    tests: list[dict] = []


class VersionIn(BaseModel):
    body: dict
    tests: list[dict] = []
    note: str | None = Field(default=None, max_length=300)


def _pv(v: PolicyVersion) -> dict:
    return {"n": v.n, "state": v.state, "tests_passed": v.tests_passed, "body": v.body_json, "tests": v.tests_json, "note": v.note, "created_at": v.created_at.isoformat()}


@router.get("/sam/policies")
async def policies(kind: str | None = None, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(Policy).order_by(Policy.kind, Policy.key)
    if kind:
        q = q.where(Policy.kind == kind)
    return {"items": [{"id": p.id, "kind": p.kind, "key": p.key, "name": p.name, "description": p.description, "active_version": p.active_version} for p in (await db.scalars(q)).all()]}


@router.get("/sam/policies/{pid}")
async def policy_detail(pid: str, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    p = await db.get(Policy, pid)
    if p is None:
        raise AppError("NOT_FOUND", "Policy not found.")
    vs = (await db.scalars(select(PolicyVersion).where(PolicyVersion.policy_id == pid).order_by(PolicyVersion.n.desc()))).all()
    recent = (await db.scalars(select(PolicyDecision).where(PolicyDecision.policy_id == pid).order_by(PolicyDecision.at.desc()).limit(20))).all()
    return {"id": p.id, "kind": p.kind, "key": p.key, "name": p.name, "description": p.description, "active_version": p.active_version, "versions": [_pv(v) for v in vs],
            "recent_decisions": [{"id": d.id, "at": d.at.isoformat(), "version": d.policy_version, "decision": d.decision, "rule": d.matched_rule, "subject": f"{d.subject_type}:{d.subject_id}", "explain": store.explain(d)} for d in recent]}


@router.post("/sam/policies")
async def create_policy(body: PolicyIn, ctx: Ctx = Depends(require_bo("bo.policy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.kind not in store.KINDS:
        raise AppError("VALIDATION_ERROR", f"The kind must be one of {', '.join(store.KINDS)}.")
    if await db.scalar(select(Policy.id).where(Policy.key == body.key)):
        raise AppError("CONFLICT", "A policy with that key already exists. Add a version to it instead.")
    p = Policy(id=uuid7(), kind=body.kind, key=body.key, name=body.name, description=body.description, created_by=ctx.user_id)
    db.add(p)
    await db.flush()
    v = await store.new_version(db, p.id, body.body, body.tests, "First version")
    await audit(db, ctx, "config.policy_created", "policy", p.id, after={"key": body.key, "kind": body.kind})
    return {"id": p.id, "version": _pv(v)}


@router.post("/sam/policies/{pid}/versions")
async def add_version(pid: str, body: VersionIn, ctx: Ctx = Depends(require_bo("bo.policy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if await db.get(Policy, pid) is None:
        raise AppError("NOT_FOUND", "Policy not found.")
    v = await store.new_version(db, pid, body.body, body.tests, body.note)
    await audit(db, ctx, "config.policy_version_added", "policy", pid, after={"version": v.n})
    return _pv(v)


@router.post("/sam/policies/{pid}/versions/{n}/tests/run")
async def run_policy_tests(pid: str, n: int, ctx: Ctx = Depends(require_bo("bo.policy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await store.get_version(db, pid, n)
    res = core.run_tests(v.body_json, v.tests_json)
    v.tests_passed = bool(res) and all(r["passed"] for r in res)
    return {"passed": v.tests_passed, "results": res}


@router.post("/sam/policies/{pid}/versions/{n}/activate")
async def activate_policy(pid: str, n: int, ctx: Ctx = Depends(require_bo("bo.policy.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await store.activate(db, pid, n)
    await audit(db, ctx, "config.policy_activated", "policy", pid, after={"version": n})
    return _pv(v)


class SimIn(BaseModel):
    version: int | None = None
    days: int = Field(default=90, ge=1, le=365)


@router.post("/sam/policies/{pid}/simulate")
async def simulate_policy(pid: str, body: SimIn, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    """ENT-36: replay the last N days of payments through the candidate version and the active one, and say what would change. Approval policies only for now."""
    p = await db.get(Policy, pid)
    if p is None:
        raise AppError("NOT_FOUND", "Policy not found.")
    if p.kind != "approval":
        raise AppError("VALIDATION_ERROR", "Simulation replays payments, so it works on approval policies. Use the test cases for other kinds.")
    cand = await store.get_version(db, pid, body.version or max((v.n for v in (await db.scalars(select(PolicyVersion).where(PolicyVersion.policy_id == pid))).all()), default=None))
    cur = await store.get_version(db, pid) if p.active_version else None
    sc = staff_scope(ctx)
    q = select(Payment).where(Payment.created_at >= utcnow() - timedelta(days=body.days), Payment.status != "DELETED")
    if sc is not None:
        q = q.where(Payment.company_id.in_(sc))
    pays = list((await db.scalars(q.limit(20000))).all())
    facts = await pfacts.payment_facts(db, pays)
    counts: dict[str, int] = {}
    changed: list[dict] = []
    for pay in pays:
        dn = core.evaluate(cand.body_json, facts[pay.id])
        counts[dn.decision] = counts.get(dn.decision, 0) + 1
        if cur is not None:
            do = core.evaluate(cur.body_json, facts[pay.id])
            if (do.decision, len(do.obligations)) != (dn.decision, len(dn.obligations)) and len(changed) < 25:
                changed.append({"payment_id": pay.id, "reference": pay.reference, "was": do.decision, "now": dn.decision, "rule": dn.matched_rule})
    return {"version": cand.n, "compared_with": cur.n if cur else None, "payments": len(pays), "days": body.days, "decisions": counts, "changed_sample": changed,
            "changed_count_in_sample": len(changed)}


class EvalIn(BaseModel):
    policy_key: str
    facts: dict


@router.post("/sam/policies/evaluate")
async def evaluate_policy(body: EvalIn, ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    """Dev tool: evaluate the active version with facts you type. Nothing is logged."""
    p = await db.scalar(select(Policy).where(Policy.key == body.policy_key))
    if p is None or p.active_version is None:
        raise AppError("NOT_FOUND", "No active policy has that key.")
    v = await store.get_version(db, p.id)
    return {**core.evaluate(v.body_json, body.facts).as_dict(), "version": v.n}


# ===================================================================== versioned configuration (SAM-137..140, 275..280)
class ConfigIn(BaseModel):
    kind: str = Field(max_length=24)
    key: str = Field(max_length=80)
    body: dict
    comment: str | None = Field(default=None, max_length=300)


class ReasonIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class ActivateIn(BaseModel):
    effective_at: datetime | None = None


def _cv(v: ConfigVersion) -> dict:
    return {"n": v.n, "state": v.state, "body": v.body_json, "maker_id": v.maker_id, "checkers": v.checkers_json, "effective_at": v.effective_at.isoformat() if v.effective_at else None,
            "ended_at": v.ended_at.isoformat() if v.ended_at else None, "comment": v.comment, "created_at": v.created_at.isoformat()}


@router.get("/sam/config/{kind}/{key}/versions")
async def config_versions(kind: str, key: str, ctx: Ctx = Depends(require_bo("bo.configcore.view")), db: AsyncSession = Depends(get_db_read)):
    return {"kind": kind, "key": key, "versions": [_cv(v) for v in await configcore.versions(db, kind, key)]}


@router.get("/sam/config/compare")
async def config_compare(kind: str, key: str, a: int, b: int, ctx: Ctx = Depends(require_bo("bo.configcore.view")), db: AsyncSession = Depends(get_db_read)):
    vs = {v.n: v for v in await configcore.versions(db, kind, key)}
    if a not in vs or b not in vs:
        raise AppError("NOT_FOUND", "One of those versions does not exist.")
    ch = configcore.diff(vs[a].body_json, vs[b].body_json)
    return {"a": a, "b": b, "changes": ch, "summary": configcore.summarise(ch)}


@router.get("/sam/config/as-of")
async def config_as_of(kind: str, key: str, at: str, ctx: Ctx = Depends(require_bo("bo.configcore.view")), db: AsyncSession = Depends(get_db_read)):
    return {"kind": kind, "key": key, "at": at, "body": await configcore.get(db, kind, key, _parse_dt(at))}


@router.post("/sam/config/propose")
async def config_propose(body: ConfigIn, ctx: Ctx = Depends(require_bo("bo.configcore.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await configcore.propose(db, ctx, body.kind, body.key, body.body, body.comment)
    return _cv(v)


@router.post("/sam/config/{kind}/{key}/{n}/submit")
async def config_submit(kind: str, key: str, n: int, ctx: Ctx = Depends(require_bo("bo.configcore.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return _cv(await configcore.submit(db, ctx, kind, key, n))


@router.post("/sam/config/{kind}/{key}/{n}/approve")
async def config_approve(kind: str, key: str, n: int, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.clients.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    return _cv(await configcore.approve(db, ctx, kind, key, n, body.reason))


@router.post("/sam/config/{kind}/{key}/{n}/activate")
async def config_activate(kind: str, key: str, n: int, body: ActivateIn, ctx: Ctx = Depends(require_bo("bo.configcore.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return _cv(await configcore.activate(db, ctx, kind, key, n, body.effective_at))


@router.post("/sam/config/{kind}/{key}/rollback")
async def config_rollback(kind: str, key: str, body: ReasonIn, ctx: Ctx = Depends(require_bo("bo.configcore.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    if not body.reason:
        raise AppError("VALIDATION_ERROR", "Give a reason for the rollback.")
    return _cv(await configcore.rollback(db, ctx, kind, key, body.reason))


# ===================================================================== audit chain (SAM-329..333)
@router.post("/sam/audit/verify")
async def audit_verify(seq_from: int = Query(1, alias="from", ge=1), seq_to: int | None = Query(None, alias="to"), ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db_read)):
    t0 = datetime.now()
    r = await chain.verify(db, seq_from, seq_to)
    return {**r, "ms": int((datetime.now() - t0).total_seconds() * 1000)}


@router.get("/sam/audit/seals")
async def audit_seals(ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(AuditSeal).order_by(AuditSeal.to_seq.desc()).limit(100))).all()
    return {"items": [to_dict(r) for r in rows], "valid": (await chain.verify_seals(db))["valid"]}


@router.post("/sam/audit/seal")
async def audit_seal(ctx: Ctx = Depends(require_bo("bo.audit.seal")), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        row = await chain.seal(db, ctx.user_id)
    except ValueError as e:
        raise AppError("CONFLICT", str(e)) from None
    if row is None:
        return {"sealed": False, "message": "Nothing new to seal."}
    return {"sealed": True, "seal": to_dict(row)}


@router.get("/sam/model-inventory")
async def model_inventory(ctx: Ctx = Depends(require_bo("bo.policy.view")), db: AsyncSession = Depends(get_db_read)):
    return {"items": [to_dict(m) for m in (await db.scalars(select(ModelInventory).order_by(ModelInventory.kind, ModelInventory.key))).all()]}


_ = (and_, clock)
