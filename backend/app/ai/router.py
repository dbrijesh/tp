"""Agents API (spec 11). Runs are started with a POST and watched over a server-sent event stream that can be resumed. Every endpoint declares access; business data is only reached through
the semantic layer with the caller's own scope."""
from __future__ import annotations

import asyncio
import json
import logging
import zlib
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import config, export, runtime, sq
from app.ai.agents import analyst, studio
from app.ai.gateway import LLMError
from app.ai.runtime import ACTIVE, CANCELLED, WAITERS
from app.core.audit import audit
from app.core.config import settings
from app.core.db import get_db, get_db_read, get_db_write, read_session, write_session
from app.core.deps import Ctx, authenticated, build_ctx, require, require_bo
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.ai import (AiBrief, AiDashboard, AiDashboardVersion, AiFact, AiFeedback, AiRecipe, AiResult, AiRun, AiRunEvent, AiSession, AiStep, AiToolCall, LlmUsage)

router = APIRouter(prefix="/ai", tags=["ai"])
log = logging.getLogger("etreasury.ai")
TASKS: set[asyncio.Task] = set()
MAX_RUNS_PER_HOUR = 30
MAX_STREAMS = 5
MAX_IMAGE = 5 * 1024 * 1024
AGENTS = ("dashboard_studio", "report_analyst", "cash_simulator", "cash_navigator")


# ---- helpers ---------------------------------------------------------------------------------------------------------------------------------------
async def _own_session(db: AsyncSession, ctx: Ctx, sid: str) -> AiSession:
    s = await db.get(AiSession, sid)
    if s is None or s.user_id != ctx.user_id or s.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "That conversation was not found.")
    return s


async def _own_run(db: AsyncSession, ctx: Ctx, rid: str) -> AiRun:
    r = await db.get(AiRun, rid)
    if r is None or r.user_id != ctx.user_id or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "That run was not found.")
    return r


async def _check_rate(db: AsyncSession, ctx: Ctx) -> None:
    n = await db.scalar(select(func.count()).select_from(AiRun).where(AiRun.user_id == ctx.user_id, AiRun.started_at > utcnow() - timedelta(hours=1))) or 0
    if n >= MAX_RUNS_PER_HOUR:
        raise AppError("RATE_LIMITED", f"You have started {MAX_RUNS_PER_HOUR} assistant runs in the last hour. Wait a few minutes and try again.")


def _spawn(coro) -> None:  # noqa: ANN001
    t = asyncio.create_task(coro)
    TASKS.add(t)
    t.add_done_callback(TASKS.discard)


async def _execute(sid: str, rid: str, agent: str, text: str, context: dict, kind: str, image: tuple[bytes, str] | None = None, pack: str | None = None, template_only: bool = False) -> None:
    """The background half of a run. Failure becomes a plain message and a failed run, never a stack trace in the browser."""
    st = None
    try:
        st = await runtime.start_state(sid, rid, agent, context)
        st.template_only = template_only
        if agent == "dashboard_studio":
            out = await studio.run(st, text, kind, image)
        elif agent in ("cash_simulator", "cash_navigator"):
            from app.cash import agents as cash_agents

            out = await cash_agents.run(st, text)
        elif pack:
            out = await analyst.run_pack(st, pack, context.get("preset"))
        else:
            out = await analyst.run(st, text, kind)
        if st.cancelled():
            await runtime.finish_run(st, "cancelled")
            return
        async with write_session() as s:
            sess = await s.get(AiSession, sid)
            if sess:
                msgs = list(sess.messages_json or [])
                msgs.append({"role": "assistant", "run_id": rid, "text": out.get("summary"), "brief_id": out.get("brief_id")})
                sess.messages_json = msgs
                if out.get("spec"):
                    sess.context_json = {**(sess.context_json or {}), "current": out["spec"]}
                if not sess.title:
                    sess.title = (text or "")[:80]
        await runtime.finish_run(st, "finished", outcome={k: v for k, v in out.items() if k != "spec"})
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("ai run failed")
        msg = getattr(e, "message", None) or "Something went wrong while working on this. Nothing was changed. Try again, or ask in a simpler way."
        if st is None:
            return
        await runtime.finish_run(st, "failed", error=msg)


async def _start(db: AsyncSession, ctx: Ctx, sess: AiSession, text: str, context: dict, kind: str = "message", image: tuple[bytes, str] | None = None, pack: str | None = None, template_only: bool = False, agent: str | None = None) -> dict:
    """`agent` lets a Studio session ask the Analyst a question (Explain on a widget) while sharing its facts."""
    await _check_rate(db, ctx)
    agent = agent or sess.agent
    rid = await _create_run_in(db, ctx, sess, text, kind, agent)
    ctx_all = {**(sess.context_json or {}), **{k: v for k, v in (context or {}).items() if v is not None}}
    msgs = list(sess.messages_json or [])
    msgs.append({"role": "user", "text": text, "run_id": rid})
    sess.messages_json = msgs
    await audit(db, ctx, "ai.run.start", "ai_run", rid, after={"agent": agent, "kind": kind, "mode": config.mode(), "text": text[:200]})
    await db.flush()
    sid = sess.id
    _spawn(_delayed(sid, rid, agent, text, ctx_all, kind, image, pack, template_only))
    return {"run_id": rid, "session_id": sid}


async def _delayed(*a: Any) -> None:
    await asyncio.sleep(0.05)       # let the request commit first; writers are serialised so the run's first write waits for it anyway
    await _execute(*a)


async def _create_run_in(db: AsyncSession, ctx: Ctx, sess: AiSession, text: str, kind: str, agent: str) -> str:
    rid = uuid7()
    db.add(AiRun(id=rid, session_id=sess.id, user_id=ctx.user_id, company_id=ctx.company_id, agent=agent, kind=kind, request_text=text[:4000], mode=config.mode(), status="running"))
    return rid


# ---- status and sessions ---------------------------------------------------------------------------------------------------------------------------
@router.get("/status")
async def status(ctx: Ctx = Depends(authenticated())):
    """What the browser needs to explain itself: mode, whether a key is set, privacy level. Never the key."""
    return {"mode": config.mode(), "has_key": config.has_key(), "privacy": "strict" if config.strict() else "standard", "models": {r: (m or {}).get("model") for r, m in (config.models().get("roles") or {}).items()} if ctx.has("assistant.use") else {},
            "offline_note": "No model key is set, so answers use the built-in analysis. Numbers are the same; wording is simpler." if config.mode() == "offline" else None}


class SessionIn(BaseModel):
    agent: str
    context: dict = Field(default_factory=dict)


@router.post("/sessions")
async def create_session(body: SessionIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.agent not in AGENTS:
        raise AppError("VALIDATION_ERROR", "The agent must be dashboard_studio or report_analyst.")
    s = AiSession(id=uuid7(), agent=body.agent, user_id=ctx.user_id, company_id=ctx.company_id, context_json=body.context, messages_json=[], created_by=ctx.user_id)
    db.add(s)
    await db.flush()
    return {"id": s.id, "agent": s.agent}


@router.get("/sessions")
async def list_sessions(agent: str | None = None, limit: int = Query(30, le=100), ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AiSession).where(AiSession.user_id == ctx.user_id, AiSession.company_id == ctx.company_id).order_by(AiSession.created_at.desc()).limit(limit)
    if agent:
        q = q.where(AiSession.agent == agent)
    return {"items": [{"id": s.id, "agent": s.agent, "title": s.title, "created_at": s.created_at.isoformat(timespec="seconds")} for s in (await db.scalars(q)).all()]}


@router.get("/sessions/{sid}")
async def get_session(sid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    s = await _own_session(db, ctx, sid)
    return {"id": s.id, "agent": s.agent, "title": s.title, "messages": s.messages_json or [], "context": s.context_json or {}}


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    context: dict = Field(default_factory=dict)       # selected widget / point / fact, filters, current canvas


@router.post("/sessions/{sid}/messages")
async def post_message(sid: str, body: MessageIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    sess = await _own_session(db, ctx, sid)
    return await _start(db, ctx, sess, body.text.strip(), body.context)


class ExplainIn(BaseModel):
    kind: str = "why"                              # why | what
    fact_id: str | None = None
    result_id: str | None = None
    point: str | None = None                       # a date or category on a chart
    widget: str | None = None


@router.post("/sessions/{sid}/explain")
async def explain(sid: str, body: ExplainIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """Click a number or a point and ask why (RA-15). The question is built from the fact or point, so the agent answers about exactly what was clicked."""
    sess = await _own_session(db, ctx, sid)
    label, point = "this", body.point
    if body.fact_id:
        f = await db.get(AiFact, (sid, body.fact_id))
        if f is None:
            raise AppError("NOT_FOUND", "That number was not found.")
        label = f.label.lower()
        point = point or (f.source_json or {}).get("row_key")
        base = (f.source_json or {}).get("description") or label
        text = f"Why is {label} what it is?" if body.kind == "why" and not point else (f"Why did {label} change?" if body.kind == "why" else f"What is behind {label}?")
        ctxm = {"selected": {"fact": body.fact_id, "point": point, "result_id": f.source_json.get("result_id") if f.source_json else None}, "basis": base}
    else:
        text = f"Why was it like that on {point}?" if body.kind == "why" and point else "What is behind this?"
        ctxm = {"selected": {"point": point, "result_id": body.result_id, "widget": body.widget}}
    return await _start(db, ctx, sess, text, ctxm, kind="message", agent="report_analyst")


@router.post("/sessions/{sid}/sketch")
async def sketch(sid: str, file: UploadFile = File(...), text: str = Form(""), ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Photo or screenshot of a layout (DS-14). Images are read in memory and never stored."""
    sess = await _own_session(db, ctx, sid)
    if sess.agent != "dashboard_studio":
        raise AppError("VALIDATION_ERROR", "Sketches go to Dashboard Studio.")
    mime = (file.content_type or "").lower()
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        raise AppError("VALIDATION_ERROR", "Upload a PNG, JPEG or WebP image.")
    data = await file.read()
    if len(data) > MAX_IMAGE:
        raise AppError("VALIDATION_ERROR", "That image is larger than 5 MB. Use a smaller photo.")
    if not data[:12].startswith((b"\x89PNG", b"\xff\xd8\xff", b"RIFF")):
        raise AppError("VALIDATION_ERROR", "That file does not look like an image.")
    return await _start(db, ctx, sess, text or "Build a dashboard from this sketch", {}, kind="sketch", image=(data, mime))


# ---- run lifecycle ---------------------------------------------------------------------------------------------------------------------------------
@router.get("/runs/{rid}/events")
async def run_events(rid: str, request: Request, after: int = 0, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    await _own_run(db, ctx, rid)
    uid = ctx.user_id
    last = request.headers.get("last-event-id")
    if last and last.isdigit():
        after = max(after, int(last))
    if ACTIVE.get(uid, 0) >= MAX_STREAMS:
        raise AppError("RATE_LIMITED", "You have too many live views open. Close one and try again.")

    async def gen():  # noqa: ANN202
        ACTIVE[uid] = ACTIVE.get(uid, 0) + 1
        try:
            yield "retry: 1500\n\n"
            async for e in runtime.event_stream(rid, after):
                yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e['payload'], default=str)}\n\n"
                if await request.is_disconnected():
                    return
        finally:
            ACTIVE[uid] = max(0, ACTIVE.get(uid, 1) - 1)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{rid}")
async def run_detail(rid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """The run inspector: what was asked, which tools ran, which models were used and what it cost."""
    r = await _own_run(db, ctx, rid)
    steps = (await db.scalars(select(AiStep).where(AiStep.run_id == rid).order_by(AiStep.seq))).all()
    tools = (await db.scalars(select(AiToolCall).where(AiToolCall.run_id == rid).order_by(AiToolCall.seq))).all()
    return {"id": r.id, "agent": r.agent, "kind": r.kind, "status": r.status, "mode": r.mode, "request": r.request_text, "started_at": r.started_at.isoformat(timespec="seconds"), "basic_mode": r.basic_mode, "error": r.error,
            "cost_usd": round(r.cost_micro / 1e6, 4), "model_calls": r.model_calls, "tool_calls": r.tool_calls, "outcome": r.outcome_json,
            "steps": [{"seq": s.seq, "role": s.role, "model": s.model_used or s.model_requested, "provider": s.provider, "tokens_in": s.tokens_in, "tokens_out": s.tokens_out, "cost_usd": round(s.cost_micro / 1e6, 5), "latency_ms": s.latency_ms, "error": s.error,
                       "via": (s.request_redacted_json or {}).get("via")} for s in steps],
            "tools": [{"seq": t.seq, "tool": t.tool, "label": t.label, "rows": t.rows, "ms": t.ms, "error": t.error, "args": t.args_json} for t in tools]}


@router.post("/runs/{rid}/cancel")
async def cancel(rid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await _own_run(db, ctx, rid)
    if r.status in ("running", "waiting"):
        CANCELLED.add(rid)
        fut = WAITERS.get(rid)
        if fut and not fut.done():
            fut.set_result("")
    return {"ok": True}


class ClarifyIn(BaseModel):
    answer: str = Field(max_length=300)


@router.post("/runs/{rid}/clarify")
async def clarify(rid: str, body: ClarifyIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    await _own_run(db, ctx, rid)
    fut = WAITERS.get(rid)
    if fut is None or fut.done():
        raise AppError("CONFLICT", "That question is no longer waiting for an answer.")
    fut.set_result(body.answer)
    return {"ok": True}


# ---- facts and results -----------------------------------------------------------------------------------------------------------------------------
def _fact_json(f: AiFact) -> dict:
    ex = f.extra_json or {}
    from decimal import Decimal
    from app.ai.facts import Fact, format_fact
    val: Any = f.value
    try:
        val = int(Decimal(f.value)) if f.unit == "count" else (Decimal(f.value) if f.unit in ("currency", "percent", "number", "days") else f.value)
    except Exception:  # noqa: BLE001
        pass
    fa = Fact(id=f.key, value=val, unit=f.unit, currency=f.currency, label=f.label, delta=Decimal(ex["delta"]) if ex.get("delta") else None, pct=Decimal(ex["pct"]) if ex.get("pct") else None, rank=ex.get("rank"), rank_of=ex.get("rank_of"), source=f.source_json or {}, as_of=f.as_of)
    d = fa.public()
    d["exact"] = f.value
    return d


@router.get("/sessions/{sid}/facts")
async def facts(sid: str, ids: str | None = None, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    await _own_session(db, ctx, sid)
    q = select(AiFact).where(AiFact.session_id == sid)
    if ids:
        q = q.where(AiFact.key.in_([i for i in ids.split(",") if i][:200]))
    return {"facts": {f.key: _fact_json(f) for f in (await db.scalars(q)).all()}}


@router.get("/sessions/{sid}/facts/{key}")
async def fact_detail(sid: str, key: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """The provenance card: exact value, the query behind it, the rows it came from."""
    await _own_session(db, ctx, sid)
    f = await db.get(AiFact, (sid, key))
    if f is None:
        raise AppError("NOT_FOUND", "That number was not found.")
    out = _fact_json(f)
    rid = (f.source_json or {}).get("result_id")
    res = await db.get(AiResult, rid) if rid else None
    if res and res.company_id == ctx.company_id:
        out["query"] = res.sq_json
        out["description"] = (res.meta_json or {}).get("description")
        rows = json.loads(zlib.decompress(res.rows_blob))
        rk = (f.source_json or {}).get("row_key")
        out["rows"] = rows[:5] if not rk else [r for r in rows if rk in " / ".join(str(v) for v in r.values())][:5]
    return out


@router.get("/results/{rid}")
async def get_result(rid: str, offset: int = 0, limit: int = Query(200, le=1000), ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    res = await db.get(AiResult, rid)
    if res is None or res.company_id != ctx.company_id or res.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "That result was not found or has expired.")
    rows = json.loads(zlib.decompress(res.rows_blob))
    return {"result_id": rid, "columns": res.columns_json, "rows": rows[offset: offset + limit], "row_count": res.row_count, "query": res.sq_json, **(res.meta_json or {})}


# ---- dashboards ------------------------------------------------------------------------------------------------------------------------------------
class DashSave(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    spec: dict
    run_id: str | None = None
    note: str | None = None


def _dash_json(d: AiDashboard, full: bool = False) -> dict:
    out = {"id": d.id, "title": d.title, "version": d.ai_version, "owner_id": d.owner_id, "shared_with": d.shared_with_json or [], "updated_at": (d.updated_at or d.created_at).isoformat(timespec="seconds") if hasattr(d, "updated_at") else None, "widgets": len((d.dashspec_json or {}).get("widgets", []))}
    if full:
        out["spec"] = d.dashspec_json
    return out


async def _dash(db: AsyncSession, ctx: Ctx, did: str, edit: bool = False) -> AiDashboard:
    d = await db.get(AiDashboard, did)
    if d is None or d.company_id != ctx.company_id or (d.owner_id != ctx.user_id and (edit or ctx.user_id not in (d.shared_with_json or []))):
        raise AppError("NOT_FOUND", "That dashboard was not found.")
    return d


@router.post("/dashboards")
async def save_dashboard(body: DashSave, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.ai.schemas import DashSpec
    DashSpec.model_validate(body.spec)
    d = AiDashboard(id=uuid7(), owner_id=ctx.user_id, company_id=ctx.company_id, title=body.title.strip(), dashspec_json=body.spec, ai_version=1, created_by_run_id=body.run_id, shared_with_json=[], created_by=ctx.user_id)
    db.add(d)
    db.add(AiDashboardVersion(dashboard_id=d.id, version=1, dashspec_json=body.spec, run_id=body.run_id, note=body.note or "First version"))
    await audit(db, ctx, "ai.dashboard.save", "ai_dashboard", d.id, after={"title": d.title, "widgets": len(body.spec.get("widgets", []))})
    await db.flush()
    return _dash_json(d)


@router.get("/dashboards")
async def list_dashboards(ctx: Ctx = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(AiDashboard).where(AiDashboard.company_id == ctx.company_id).order_by(AiDashboard.created_at.desc()))).all()
    return {"items": [_dash_json(d) | {"mine": d.owner_id == ctx.user_id} for d in rows if d.owner_id == ctx.user_id or ctx.user_id in (d.shared_with_json or [])]}


@router.get("/dashboards/{did}")
async def get_dashboard(did: str, ctx: Ctx = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return _dash_json(await _dash(db, ctx, did), full=True)


@router.put("/dashboards/{did}")
async def update_dashboard(did: str, body: DashSave, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.ai.schemas import DashSpec
    DashSpec.model_validate(body.spec)
    d = await _dash(db, ctx, did, edit=True)
    d.ai_version += 1
    d.title, d.dashspec_json = body.title.strip(), body.spec
    db.add(AiDashboardVersion(dashboard_id=d.id, version=d.ai_version, dashspec_json=body.spec, run_id=body.run_id, note=body.note or "Edited"))
    await audit(db, ctx, "ai.dashboard.update", "ai_dashboard", d.id, after={"version": d.ai_version})
    return _dash_json(d)


@router.delete("/dashboards/{did}")
async def delete_dashboard(did: str, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await _dash(db, ctx, did, edit=True)
    for v in (await db.scalars(select(AiDashboardVersion).where(AiDashboardVersion.dashboard_id == did))).all():
        await db.delete(v)
    await db.delete(d)
    await audit(db, ctx, "ai.dashboard.delete", "ai_dashboard", did)
    return {"ok": True}


@router.get("/dashboards/{did}/versions")
async def versions(did: str, ctx: Ctx = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db, scope="function")):
    await _dash(db, ctx, did)
    vs = (await db.scalars(select(AiDashboardVersion).where(AiDashboardVersion.dashboard_id == did).order_by(AiDashboardVersion.version.desc()))).all()
    return {"items": [{"version": v.version, "note": v.note, "at": v.created_at.isoformat(timespec="seconds"), "widgets": len((v.dashspec_json or {}).get("widgets", []))} for v in vs]}


@router.post("/dashboards/{did}/versions/{ver}/restore")
async def restore(did: str, ver: int, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await _dash(db, ctx, did, edit=True)
    v = await db.get(AiDashboardVersion, (did, ver))
    if v is None:
        raise AppError("NOT_FOUND", "That version was not found.")
    d.ai_version += 1
    d.dashspec_json = v.dashspec_json
    db.add(AiDashboardVersion(dashboard_id=did, version=d.ai_version, dashspec_json=v.dashspec_json, note=f"Restored version {ver}"))
    await audit(db, ctx, "ai.dashboard.restore", "ai_dashboard", did, after={"from": ver, "version": d.ai_version})
    return _dash_json(d, full=True)


class ShareIn(BaseModel):
    user_ids: list[str] = Field(max_length=50)


@router.post("/dashboards/{did}/share")
async def share(did: str, body: ShareIn, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Sharing is the user's click (spec 4). Only colleagues in the same company; they get read access and see data within their own entitlements."""
    from app.models.identity import User
    d = await _dash(db, ctx, did, edit=True)
    ok = (await db.scalars(select(User.id).where(User.id.in_(body.user_ids), User.company_id == ctx.company_id))).all()
    d.shared_with_json = sorted(set(ok))
    await audit(db, ctx, "ai.dashboard.share", "ai_dashboard", did, after={"shared_with": d.shared_with_json})
    return _dash_json(d)


@router.get("/colleagues")
async def colleagues(ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """People in your company a dashboard can be shared with. Names and IDs only."""
    from app.models.identity import User
    rows = (await db.scalars(select(User).where(User.company_id == ctx.company_id, User.id != ctx.user_id, User.status == "active").order_by(User.display_name).limit(200))).all()
    return {"items": [{"id": u.id, "name": u.display_name, "login_id": u.login_id} for u in rows]}


async def _adhoc(ctx: Ctx, agent: str, kind: str) -> runtime.RunState:
    """A session and run just to hold facts for a refresh or recipe run. No model is involved."""
    sid = uuid7()
    async with write_session() as s:
        s.add(AiSession(id=sid, agent=agent, user_id=ctx.user_id, company_id=ctx.company_id, context_json={}, messages_json=[], title=kind))
    rid = await runtime.create_run(sid, ctx.user_id, ctx.company_id, agent, kind, kind)
    st = await runtime.start_state(sid, rid, agent, {})
    st.template_only = True
    return st


@router.get("/dashboards/{did}/refresh")
async def refresh(did: str, ctx: Ctx = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db_read, scope="function")):
    """Re-run every widget and rewrite captions from templates. No model call, so it is free and fast (DS-13). A GET so it runs on a read-only session: it keeps its facts in its own short writes,
    and a POST would hold the request writer lock while those writes wait for it."""
    d = await _dash(db, ctx, did)
    spec = d.dashspec_json
    st = await _adhoc(ctx, "dashboard_studio", "refresh")
    try:
        out = await studio.refresh(st, spec)
        await runtime.finish_run(st, "finished", outcome={"summary": "Refreshed"})
    except Exception:  # noqa: BLE001
        await runtime.finish_run(st, "failed", error="Refresh failed")
        raise AppError("INTERNAL", "The dashboard could not be refreshed. Try again in a moment.")
    facts_json = {k: f.public() for k, f in st.facts.facts.items()}
    return {**out, "facts": facts_json, "session_id": st.session_id, "title": d.title, "spec": spec}


class PinIn(BaseModel):
    result_id: str
    title: str = Field(max_length=160)
    session_id: str
    chart: dict | None = None


@router.post("/dashboards/{did}/pin")
async def pin(did: str, body: PinIn, ctx: Ctx = Depends(require("dashboard.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Pin a chart from a Brief onto a dashboard (RA-16): the same query becomes a widget at the bottom."""
    d = await _dash(db, ctx, did, edit=True)
    res = await db.get(AiResult, body.result_id)
    if res is None or res.company_id != ctx.company_id or res.session_id != body.session_id or not res.sq_json:
        raise AppError("NOT_FOUND", "That result has no query to pin. Pin a chart that came from your data.")
    spec = json.loads(json.dumps(d.dashspec_json))
    bottom = max([w["layout"]["y"] + w["layout"]["h"] for w in spec["widgets"]] or [0])
    spec["widgets"].append({"id": f"w_{uuid7()[:8]}", "type": "chart", "title": body.title, "query": res.sq_json, "chart": body.chart or None, "layout": {"x": 0, "y": bottom, "w": 6, "h": 3}})
    d.ai_version += 1
    d.dashspec_json = spec
    db.add(AiDashboardVersion(dashboard_id=did, version=d.ai_version, dashspec_json=spec, note=f"Pinned '{body.title}'"))
    await audit(db, ctx, "ai.dashboard.pin", "ai_dashboard", did, after={"title": body.title})
    return _dash_json(d, full=True)


# ---- Briefs, recipes, packs ------------------------------------------------------------------------------------------------------------------------
@router.get("/briefs")
async def list_briefs(saved: bool = True, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AiBrief).where(AiBrief.owner_id == ctx.user_id, AiBrief.company_id == ctx.company_id).order_by(AiBrief.created_at.desc()).limit(50)
    if saved:
        q = q.where(AiBrief.saved.is_(True))
    return {"items": [{"id": b.id, "title": b.title, "headline": (b.brief_json or {}).get("headline"), "saved": b.saved, "session_id": b.session_id, "created_at": b.created_at.isoformat(timespec="seconds")} for b in (await db.scalars(q)).all()]}


async def _brief(db: AsyncSession, ctx: Ctx, bid: str) -> AiBrief:
    b = await db.get(AiBrief, bid)
    if b is None or b.owner_id != ctx.user_id or b.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "That Brief was not found.")
    return b


@router.get("/briefs/{bid}")
async def get_brief(bid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await _brief(db, ctx, bid)
    ids = {blk.get("result_id") for sec in (b.brief_json or {}).get("sections", []) for blk in sec.get("blocks", []) if blk.get("result_id")}
    results = {}
    for rid in ids:
        r = await db.get(AiResult, rid)
        if r and r.company_id == ctx.company_id:
            results[rid] = {"result_id": rid, "columns": r.columns_json, "rows": json.loads(zlib.decompress(r.rows_blob))[:200], "row_count": r.row_count, **(r.meta_json or {})}
    return {"id": b.id, "session_id": b.session_id, "brief": b.brief_json, "saved": b.saved, "facts": b.facts_snapshot_json, "results": results}


@router.post("/briefs/{bid}/save")
async def save_brief(bid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await _brief(db, ctx, bid)
    b.saved = True
    await audit(db, ctx, "ai.brief.save", "ai_brief", bid, after={"title": b.title})
    return {"ok": True}


@router.get("/briefs/{bid}/export")
async def export_brief(bid: str, format: str = Query("pdf", pattern="^(pdf|xlsx)$"), ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db_write, scope="function")):
    b = await _brief(db, ctx, bid)
    st = await runtime.start_state(b.session_id, "", b.brief_json.get("mode", "report_analyst"), {})
    ids = {blk.get("result_id") for sec in b.brief_json.get("sections", []) for blk in sec.get("blocks", []) if blk.get("result_id")}
    results: dict[str, dict] = {}
    for rid in ids:
        r = await db.get(AiResult, rid)
        if r and r.company_id == ctx.company_id:
            results[rid] = {"columns": r.columns_json, "rows": json.loads(zlib.decompress(r.rows_blob))}
    await audit(db, ctx, "ai.brief.export", "ai_brief", bid, after={"format": format})
    data = export.to_pdf(st, b.brief_json, results) if format == "pdf" else export.to_xlsx(st, b.brief_json, results)
    mt = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="brief-{bid[:8]}.{format}"'})


class RecipeIn(BaseModel):
    brief_id: str
    name: str = Field(min_length=1, max_length=160)


@router.post("/recipes")
async def create_recipe(body: RecipeIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    """Keep a Brief as a Recipe (RA-18): the question, the plan and the period become a repeatable report that re-runs with no model call."""
    b = await _brief(db, ctx, body.brief_id)
    run = await db.get(AiRun, b.run_id) if b.run_id else None
    text = (run.request_text if run else None) or b.brief_json.get("question") or b.title
    rec = AiRecipe(id=uuid7(), owner_id=ctx.user_id, company_id=ctx.company_id, name=body.name.strip(), params_schema_json={"period": {"type": "string", "default": None, "label": "Period"}}, steps_json=[{"question": text}], layout_json={"mode": b.brief_json.get("mode")},
                   templates_json={}, schedule_json={}, status="active", created_from_brief_id=b.id, created_by=ctx.user_id)
    db.add(rec)
    await audit(db, ctx, "ai.recipe.create", "ai_recipe", rec.id, after={"name": rec.name, "question": text[:200]})
    await db.flush()
    return {"id": rec.id, "name": rec.name}


@router.get("/recipes")
async def list_recipes(ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(AiRecipe).where(AiRecipe.owner_id == ctx.user_id, AiRecipe.company_id == ctx.company_id).order_by(AiRecipe.created_at.desc()))).all()
    return {"items": [{"id": r.id, "name": r.name, "question": (r.steps_json or [{}])[0].get("question"), "status": r.status, "status_reason": r.status_reason, "last_run_at": r.last_run_at.isoformat(timespec="seconds") if r.last_run_at else None} for r in rows]}


class RecipeRun(BaseModel):
    period: str | None = None


@router.post("/recipes/{rid}/run")
async def run_recipe(rid: str, body: RecipeRun, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(AiRecipe, rid)
    if r is None or r.owner_id != ctx.user_id or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "That Recipe was not found.")
    if body.period and body.period not in __import__("app.ai.tools", fromlist=["glossary"]).glossary()["presets"]:
        raise AppError("VALIDATION_ERROR", "That period is not one I know. Try last_month, last_quarter or last_30_days.")
    sess = AiSession(id=uuid7(), agent="report_analyst", user_id=ctx.user_id, company_id=ctx.company_id, context_json={}, messages_json=[], title=r.name, created_by=ctx.user_id)
    db.add(sess)
    r.last_run_at = utcnow()
    out = await _start(db, ctx, sess, (r.steps_json or [{}])[0].get("question") or r.name, {"preset": body.period} if body.period else {}, kind="recipe", template_only=True)
    await audit(db, ctx, "ai.recipe.run", "ai_recipe", rid, after={"period": body.period, "run_id": out["run_id"]})
    return out


@router.delete("/recipes/{rid}")
async def delete_recipe(rid: str, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(AiRecipe, rid)
    if r is None or r.owner_id != ctx.user_id or r.company_id != ctx.company_id:
        raise AppError("NOT_FOUND", "That Recipe was not found.")
    await db.delete(r)
    return {"ok": True}


@router.get("/packs")
async def list_packs(ctx: Ctx = Depends(require("assistant.use"))):
    return {"items": [{"id": p["id"], "name": p["name"], "description": p["description"], "sections": [s["heading"] for s in p["sections"]], "default_period": p.get("default_period")} for p in analyst.packs().values()]}


class PackRun(BaseModel):
    period: str | None = None


@router.post("/packs/{pid}/run")
async def run_pack(pid: str, body: PackRun, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    pk = analyst.packs().get(pid)
    if pk is None:
        raise AppError("NOT_FOUND", "That pack was not found.")
    sess = AiSession(id=uuid7(), agent="report_analyst", user_id=ctx.user_id, company_id=ctx.company_id, context_json={}, messages_json=[], title=pk["name"], created_by=ctx.user_id)
    db.add(sess)
    return await _start(db, ctx, sess, pk["name"], {"preset": body.period or pk.get("default_period")}, kind="pack", pack=pid)


# ---- semantic layer, feedback, admin ---------------------------------------------------------------------------------------------------------------
@router.get("/semantic/catalogue")
async def catalogue(ctx: Ctx = Depends(require("assistant.use"))):
    return {"summary": sq.catalogue_summary(ctx)}


class QueryIn(BaseModel):
    sq: dict


@router.post("/semantic/query")
async def semantic_query(body: QueryIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db_read, scope="function")):
    """Run a Semantic Query as the caller. This is the only way an agent reaches data, so it is also a good way to see what an agent saw."""
    q = sq.SQ.model_validate(body.sq)
    bad = sq.validate(q, ctx)
    if bad:
        raise AppError("VALIDATION_ERROR", "; ".join(bad[:3]))
    res = await sq.run(db, ctx, q)
    return {k: res[k] for k in ("columns", "rows", "row_count", "totals", "range", "description", "as_of") if k in res}


class FeedbackIn(BaseModel):
    run_id: str | None = None
    target_type: str = Field(pattern="^(answer|widget|brief)$")
    target_id: str | None = None
    rating: int = Field(ge=-1, le=1)
    reasons: list[str] = Field(default_factory=list, max_length=6)
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/feedback")
async def feedback(body: FeedbackIn, ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.rating == 0:
        raise AppError("VALIDATION_ERROR", "Choose thumbs up or thumbs down.")
    if body.run_id:
        await _own_run(db, ctx, body.run_id)
    db.add(AiFeedback(run_id=body.run_id, company_id=ctx.company_id, user_id=ctx.user_id, target_type=body.target_type, target_id=body.target_id, rating=body.rating, reasons_json=body.reasons, comment=body.comment))
    return {"ok": True}


@router.get("/my/usage")
async def my_usage(ctx: Ctx = Depends(require("assistant.use")), db: AsyncSession = Depends(get_db, scope="function")):
    day = utcnow().date().isoformat()
    micro = await db.scalar(select(func.coalesce(func.sum(LlmUsage.cost_micro), 0)).where(LlmUsage.day == day, LlmUsage.user_id == ctx.user_id)) or 0
    return {"today_usd": round(micro / 1e6, 4), "daily_limit_usd": settings.ai_user_daily_budget_usd, "run_limit_usd": min(settings.ai_run_budget_usd, float(config.limits().get("max_cost_usd", 0.5)))}


@router.get("/admin/overview")
async def admin_overview(days: int = Query(7, ge=1, le=90), ctx: Ctx = Depends(require_bo("bo.health.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Bank staff: models in use, spend by day and model, run outcomes. No prompts or data here; the run inspector shows redacted requests."""
    since = (utcnow() - timedelta(days=days)).date().isoformat()
    rows = (await db.execute(select(LlmUsage.day, LlmUsage.agent, LlmUsage.model, func.sum(LlmUsage.calls), func.sum(LlmUsage.tokens_in), func.sum(LlmUsage.tokens_out), func.sum(LlmUsage.cost_micro)).where(LlmUsage.day >= since).group_by(LlmUsage.day, LlmUsage.agent, LlmUsage.model).order_by(LlmUsage.day.desc()))).all()
    runs = (await db.execute(select(AiRun.agent, AiRun.status, AiRun.mode, func.count()).where(AiRun.started_at > utcnow() - timedelta(days=days)).group_by(AiRun.agent, AiRun.status, AiRun.mode))).all()
    return {"mode": config.mode(), "key_hint": config.key_hint(), "privacy": "strict" if config.strict() else "standard", "models": config.models().get("roles"), "limits": config.limits(), "budgets": {"daily_usd": settings.ai_daily_budget_usd, "user_daily_usd": settings.ai_user_daily_budget_usd, "run_usd": settings.ai_run_budget_usd},
            "usage": [{"day": d, "agent": a, "model": m, "calls": int(c or 0), "tokens_in": int(ti or 0), "tokens_out": int(to or 0), "cost_usd": round((cm or 0) / 1e6, 4)} for d, a, m, c, ti, to, cm in rows],
            "runs": [{"agent": a, "status": s, "mode": m, "count": n} for a, s, m, n in runs]}


_ = (read_session, LLMError, AiRunEvent, Request)
