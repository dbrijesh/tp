"""Agent API (SPEC_ENHANCEMENTS 8.1, 8.4): list and run agents, proposals inbox, feedback, run logs, kill switches and usage.
Client users reach agents with assistant.use plus the agent's own permission; bank staff with the agent's bank permission."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.agents.impl  # noqa: F401
from app.agents import platform as P
from app.core.db import get_db
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.models.enh22 import AgentProposal, AgentRun, AgentSwitch, AgentToolCall

router = APIRouter(tags=["agents"])


def _need_agent_user(ctx: Ctx) -> None:
    if not ctx.is_bank and not ctx.has("assistant.use"):
        raise AppError("FORBIDDEN", "You do not have access to the AI agents. Ask your administrator.")


@router.get("/agents")
async def list_agents(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """AGT-P14: the agents that fit this person, hiding switched-off and not-yet-built ones."""
    _need_agent_user(ctx)
    out = []
    for a in P.visible_to(ctx):
        if await P.is_enabled(db, a["id"]):
            out.append({k: a[k] for k in ("id", "name", "purpose", "triggers", "output", "gate")})
    return {"items": out}


class RunIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    context: dict = Field(default_factory=dict)


@router.post("/agents/{code}/run")
async def run(code: str, body: RunIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    _need_agent_user(ctx)
    return await P.run_agent(db, ctx, code, body.text, body.context)


@router.get("/agents/runs")
async def my_runs(limit: int = Query(30, le=100), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(AgentRun).where(AgentRun.user_id == ctx.user_id).order_by(AgentRun.created_at.desc()).limit(limit))).all()
    return {"items": [{"id": r.id, "agent": r.agent_code, "input": r.input_text, "answer": r.answer, "outcome": r.outcome, "at": r.created_at.isoformat()} for r in rows]}


@router.get("/agents/proposals")
async def proposals(status: str | None = Query(None, pattern="^(pending|accepted|rejected)$"), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AgentProposal).where(AgentProposal.owner_user_id == ctx.user_id).order_by(AgentProposal.created_at.desc()).limit(200)
    if status:
        q = q.where(AgentProposal.status == status)
    return {"items": [P.proposal_dict(p) for p in (await db.scalars(q)).all()]}


class AcceptIn(BaseModel):
    edits: dict = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=300)


@router.post("/agents/proposals/{pid}/accept")
async def accept(pid: str, body: AcceptIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    return P.proposal_dict(await P.accept(db, ctx, pid, body.edits, body.note))


class RejectIn(BaseModel):
    note: str | None = Field(default=None, max_length=300)


@router.post("/agents/proposals/{pid}/reject")
async def reject(pid: str, body: RejectIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    return P.proposal_dict(await P.reject(db, ctx, pid, body.note))


class FeedbackIn(BaseModel):
    rating: int = Field(ge=-1, le=1)
    comment: str | None = Field(default=None, max_length=500)
    proposal_id: str | None = None


@router.post("/agents/runs/{rid}/feedback")
async def feedback(rid: str, body: FeedbackIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    if body.rating == 0:
        raise AppError("VALIDATION_ERROR", "Choose thumbs up or thumbs down.")
    return to_dict(await P.add_feedback(db, ctx, rid, body.rating, body.comment, body.proposal_id))


# ---- SAM: run logs, switches, usage (AGT-P09, P10, P12) -------------------------------------------------------------------------------
@router.get("/sam/agents")
async def sam_agents(ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    off = {r.agent_code: r for r in (await db.scalars(select(AgentSwitch))).all()}
    glob = off.get("*")
    return {"global_enabled": glob.enabled if glob else True,
            "items": [{**{k: a[k] for k in ("id", "name", "audience", "gate", "prompt_version", "tier")}, "available": P.available(a["id"]), "enabled": off[a["id"]].enabled if a["id"] in off else True,
                       "reason": off[a["id"]].reason if a["id"] in off else None} for a in P.registry().values()]}


class SwitchIn(BaseModel):
    enabled: bool
    reason: str | None = Field(default=None, max_length=300)


@router.post("/sam/agents/{code}/switch")
async def switch(code: str, body: SwitchIn, ctx: Ctx = Depends(require_bo("bo.config.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    return to_dict(await P.set_switch(db, ctx, code, body.enabled, body.reason))


@router.get("/sam/agents/runs")
async def sam_runs(agent: str | None = None, limit: int = Query(50, le=200), ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(AgentRun).order_by(AgentRun.created_at.desc()).limit(limit)
    if agent:
        q = q.where(AgentRun.agent_code == agent)
    return {"items": [{"id": r.id, "agent": r.agent_code, "prompt_version": r.prompt_version, "user_id": r.user_id, "company_id": r.company_id, "outcome": r.outcome, "flags": r.flags_json,
                       "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "cost_micros": r.cost_micros, "latency_ms": r.latency_ms, "at": r.created_at.isoformat()} for r in (await db.scalars(q)).all()]}


@router.get("/sam/agents/runs/{rid}")
async def sam_run(rid: str, ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(AgentRun, rid)
    if r is None:
        raise AppError("NOT_FOUND", "Run not found.")
    calls = (await db.scalars(select(AgentToolCall).where(AgentToolCall.run_id == rid).order_by(AgentToolCall.seq))).all()
    return {"run": to_dict(r), "tool_calls": [to_dict(c) for c in calls]}


@router.get("/sam/agents/usage")
async def sam_usage(days: int = Query(30, ge=1, le=365), ctx: Ctx = Depends(require_bo("bo.audit.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return {"days": days, "items": await P.usage(db, days)}


# ---- chart specs (AIR-07) ----------------------------------------------------------------------------------------------------------------
class ChartIn(BaseModel):
    spec: dict


@router.post("/charts/validate")
async def chart_validate(body: ChartIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Plain-language problems with a chart spec; an empty list means it can be drawn."""
    from app.agents import charts

    return {"problems": charts.validate(body.spec), "types": sorted(charts.REQUIRED)}


@router.post("/charts/render")
async def chart_render(body: ChartIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """The spec filled with data, run under the viewer's own access. Bank-only models are refused to clients by the engine."""
    from app.agents import charts

    if not ctx.is_bank and not ctx.has("reports.run"):
        raise AppError("FORBIDDEN", "You do not have access to reports. Ask your administrator.")
    return await charts.render(db, ctx, body.spec)


@router.get("/agents/brief/latest")
async def latest_brief(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """AIR-13: the most recent Daily Treasury Brief generated for this person (by the morning job or on demand)."""
    r = await db.scalar(select(AgentRun).where(AgentRun.user_id == ctx.user_id, AgentRun.agent_code == "AGT-04", AgentRun.outcome == "ok").order_by(AgentRun.created_at.desc()).limit(1))
    return {"brief": None} if r is None else {"brief": {"run_id": r.id, "at": r.created_at.isoformat(), "answer": r.answer, "sections": (r.result_json or {}).get("data", {}).get("sections", [])}}
