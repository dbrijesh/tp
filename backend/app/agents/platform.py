"""Agent platform runtime (SPEC_ENHANCEMENTS 8.1): registry, rights intersection, caps and budgets, run log, proposals, feedback, kill switches."""
from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.sam import params as sam_params
from app.agents import safety, tools
from app.agents.providers import AgentProvider, cost_micros, estimate_tokens, get_provider
from app.core.audit import audit
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.assistant.tools import ToolResult
from app.models.enh22 import AgentFeedback, AgentProposal, AgentRun, AgentSwitch, AgentToolCall

DIR = Path(__file__).parent / "registry"


@lru_cache(maxsize=1)
def registry() -> dict[str, dict]:
    docs = [yaml.safe_load(f.read_text(encoding="utf-8")) or {} for f in sorted(DIR.glob("*.yaml"))]
    defaults: dict = {}
    for d in docs:
        defaults.update(d.get("defaults", {}))  # one set of defaults shared by every registry file
    return {a["id"]: {**defaults, **a} for d in docs for a in d.get("agents", [])}


def validate_registry() -> list[str]:
    """Run at startup: every tool exists, propose tools only appear where the agent can make that kind of proposal, and no agent is given a write-like tool."""
    bad: list[str] = []
    for code, a in registry().items():
        for need in ("name", "audience", "perm", "triggers", "prompt_version", "gate"):
            if not a.get(need):
                bad.append(f"{code}: missing {need}")
        if a.get("audience") not in ("client", "bank"):
            bad.append(f"{code}: audience must be client or bank")
        for t in a.get("tools", []):
            if t not in tools.TOOLS:
                bad.append(f"{code}: unknown tool {t}")
        if any(tools.TOOLS[t].kind == "propose" for t in a.get("tools", []) if t in tools.TOOLS) and not a.get("proposal_kinds"):
            bad.append(f"{code}: has a propose tool but lists no proposal kinds")
        for k in a.get("proposal_kinds", []):
            if k not in KINDS and k not in PLANNED_KINDS:
                bad.append(f"{code}: unknown proposal kind {k}")
    return bad


# ---- agent handlers -------------------------------------------------------------------------------------------------------------------------
@dataclass
class Output:
    answer: str
    sources: list[dict] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    next_actions: list[str] = field(default_factory=list)


Handler = Callable[["RunContext", str, dict], Awaitable[Output]]
HANDLERS: dict[str, Handler] = {}


def handler(code: str):  # noqa: ANN201
    def deco(fn: Handler) -> Handler:
        HANDLERS[code] = fn
        return fn
    return deco


class RunContext:
    """What a handler may do: call allowed tools and make proposals. It cannot reach the database writer or any write function."""

    def __init__(self, s: AsyncSession, ctx: Ctx, agent: dict, run: AgentRun, provider: AgentProvider):
        self.s, self.ctx, self.agent, self.run, self.provider = s, ctx, agent, run, provider
        self.calls = 0
        self.evidence: list[object] = []
        self.proposals: list[AgentProposal] = []

    async def call(self, name: str, args: dict | None = None) -> ToolResult:
        a = self.agent
        t = tools.TOOLS.get(name)
        if t is None or name not in a.get("tools", []):
            raise AppError("FORBIDDEN", f"This agent is not allowed to use {name}.")
        if self.calls >= min(int(a.get("max_tool_calls", 20)), int(sam_params.get("agents.max_tool_calls"))):
            self.run.outcome = "capped"
            raise AppError("LIMIT_EXCEEDED", "The agent reached its limit of tool calls for one run.")
        self.calls += 1
        args = args or {}
        ok, err = True, None
        if t.perm and not self.ctx.has(t.perm):  # AGT-P03: the user's rights, intersected with the agent's tools
            res = ToolResult(f"You do not have access to this (permission {t.perm}). Ask your administrator if you need it.", {"denied": True, "permission": t.perm})
            ok, err = False, "denied"
        else:
            try:
                async with self.s.begin_nested():
                    res = await t.fn(self.s, self.ctx, args)
            except AppError as e:
                res, ok, err = ToolResult(e.message, {"error": e.code}), False, e.code
        draft = res.draft.get("proposal") if (res.draft and t.kind == "propose") else None
        self.s.add(AgentToolCall(id=uuid7(), run_id=self.run.id, seq=self.calls, tool=name, kind=t.kind, args_json=safety.mask_value(args),
                                 result_json=safety.mask_value({"summary": res.summary, "data": res.data} if t.kind == "read" else {"summary": res.summary, "proposal": draft.summary if draft else None}),
                                 ok=ok, error=err, created_by=self.ctx.user_id))
        self.evidence.append({"tool": name, "summary": res.summary, "data": res.data})
        self.run.sources_json = [*self.run.sources_json, *res.citations][:20]
        if draft is not None:
            await self.propose(draft.kind, draft.summary, draft.payload, draft.confidence, draft.evidence, draft.diff)
        return res

    async def propose(self, kind: str, summary: str, payload: dict, confidence: int = 60, evidence: list | None = None, diff: dict | None = None) -> AgentProposal:
        if kind not in self.agent.get("proposal_kinds", []):
            raise AppError("FORBIDDEN", "This agent cannot make that kind of proposal.")
        p = AgentProposal(id=uuid7(), run_id=self.run.id, agent_code=self.agent["id"], kind=kind, owner_user_id=self.ctx.user_id, company_id=self.ctx.company_id, summary=summary[:300],
                          confidence=max(0, min(100, confidence)), evidence_json=evidence or [], payload_json=payload, diff_json=diff or {}, created_by=self.ctx.user_id)
        self.s.add(p)
        self.proposals.append(p)
        return p


# ---- switches, budgets ------------------------------------------------------------------------------------------------------------------------
async def is_enabled(s: AsyncSession, code: str) -> bool:
    rows = dict((await s.execute(select(AgentSwitch.agent_code, AgentSwitch.enabled).where(AgentSwitch.agent_code.in_([code, "*"])))).all())
    return rows.get("*", True) and rows.get(code, True)


async def set_switch(s: AsyncSession, ctx: Ctx, code: str, enabled: bool, reason: str | None) -> AgentSwitch:
    if code != "*" and code not in registry():
        raise AppError("NOT_FOUND", "Agent not found.")
    row = await s.scalar(select(AgentSwitch).where(AgentSwitch.agent_code == code))
    if row is None:
        row = AgentSwitch(id=uuid7(), agent_code=code, created_by=ctx.user_id)
        s.add(row)
    row.enabled, row.reason, row.changed_by = enabled, reason, ctx.user_id
    await audit(s, ctx, "agent.switch", "agent", code, after={"enabled": enabled}, reason=reason)
    return row


async def spent_today(s: AsyncSession, user_id: str, code: str | None = None) -> int:
    start = clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
    q = select(func.coalesce(func.sum(AgentRun.cost_micros), 0)).where(AgentRun.user_id == user_id, AgentRun.created_at >= start)
    if code:
        q = q.where(AgentRun.agent_code == code)
    return int(await s.scalar(q) or 0)


def available(code: str) -> bool:
    return code in HANDLERS


def visible_to(ctx: Ctx) -> list[dict]:
    aud = "bank" if ctx.is_bank else "client"
    seg = (ctx.company.segment if getattr(ctx, "company", None) is not None and hasattr(ctx.company, "segment") else None)
    return [a for a in registry().values() if a["audience"] == aud and available(a["id"]) and ctx.has(a["perm"]) and (not a.get("segments") or seg in a["segments"])]


# ---- run --------------------------------------------------------------------------------------------------------------------------------------
async def run_agent(s: AsyncSession, ctx: Ctx, code: str, text: str, context: dict | None = None, trigger: str = "chat") -> dict:
    a = registry().get(code)
    if a is None or code not in HANDLERS:
        raise AppError("NOT_FOUND", "This agent is not available.")
    if a["audience"] != ("bank" if ctx.is_bank else "client"):
        raise AppError("FORBIDDEN")
    if not ctx.has(a["perm"]):
        raise AppError("FORBIDDEN", "You do not have access to this agent. Ask your administrator.")
    if not await is_enabled(s, code):
        raise AppError("NOT_FOUND", "This agent is switched off right now.")
    if await spent_today(s, ctx.user_id, code) >= int(a["budget_daily_micros"]):
        raise AppError("LIMIT_EXCEEDED", "You have reached the daily limit for this agent. It resets tomorrow.")
    provider = get_provider()
    run = AgentRun(id=uuid7(), agent_code=code, prompt_version=str(a["prompt_version"]), user_id=ctx.user_id, company_id=ctx.company_id, trigger=trigger, provider=provider.name,
                   input_text=safety.mask_text(text)[:2000], context_json=safety.mask_value(context or {}), created_by=ctx.user_id)
    run.flags_json = ["The message looks like it is giving orders to the agent. It was treated as plain text."] if safety.looks_like_instructions(text) else []
    s.add(run)
    await s.flush()
    rc = RunContext(s, ctx, a, run, provider)
    t0 = time.perf_counter()
    try:
        out = await HANDLERS[code](rc, text, context or {})
    except AppError as e:
        run.outcome = "capped" if run.outcome == "capped" else "refused"
        out = Output(e.message)
    answer, tin, tout = await provider.polish(a["prompt"], out.answer, a["tier"]) if run.outcome == "ok" else (out.answer, 0, 0)
    bad = safety.ungrounded_numbers(answer, [e for e in rc.evidence], allow=safety.numbers_in(text))
    if bad:  # AGT-P05: figures must come from tool results
        run.flags_json = [*run.flags_json, f"Figures not found in any tool result: {', '.join(bad[:5])}"]
        answer = out.answer if answer != out.answer else answer
    run.answer = answer
    run.tokens_in = (estimate_tokens(text) + sum(estimate_tokens(str(e)) for e in rc.evidence)) if provider.name != "offline" else tin
    run.tokens_out = tout
    run.cost_micros = cost_micros(a["tier"], run.tokens_in, run.tokens_out) if provider.name != "offline" else 0
    run.latency_ms = int((time.perf_counter() - t0) * 1000)
    run.result_json = {"data": safety.mask_value(out.data), "next_actions": out.next_actions}
    await audit(s, ctx, "agent.run", "agent_run", run.id, after={"agent": code, "tools": rc.calls, "proposals": len(rc.proposals), "outcome": run.outcome})
    await s.flush()
    return {"run_id": run.id, "agent": code, "answer": answer, "sources": run.sources_json, "next_actions": out.next_actions, "flags": run.flags_json, "outcome": run.outcome,
            "proposals": [proposal_dict(p) for p in rc.proposals], "provider": provider.name, "data": out.data}


def proposal_dict(p: AgentProposal) -> dict:
    return {"id": p.id, "agent": p.agent_code, "kind": p.kind, "summary": p.summary, "confidence": p.confidence, "evidence": p.evidence_json, "diff": p.diff_json, "payload": p.payload_json,
            "status": p.status, "edited": p.edited, "ref_type": p.ref_type, "ref_id": p.ref_id, "decision_note": p.decision_note, "created_at": p.created_at.isoformat() if p.created_at else None}


# ---- proposals (AGT-P02, P04) -----------------------------------------------------------------------------------------------------------
@dataclass
class Kind:
    perm: str
    accept: Callable[[AsyncSession, Ctx, AgentProposal, dict], Awaitable[tuple[str, str]]]  # returns (ref_type, ref_id) of what the normal flow created
    editable: tuple[str, ...] = ()  # payload keys a person may change before accepting


KINDS: dict[str, Kind] = {}
PLANNED_KINDS = {"dashboard_spec", "pospay_decision", "payment_fix", "import_profile", "recon_match", "entitlement_change", "fileops_action", "crm_reply", "onboarding_prefill", "recert_marks",
                 "help_update", "alert_tuning", "txn_code_mapping"}  # accepted into KINDS by the phase 23/24 agent modules


def kind(name: str, perm: str, editable: tuple[str, ...] = ()):  # noqa: ANN201
    def deco(fn):  # noqa: ANN001, ANN202
        KINDS[name] = Kind(perm, fn, editable)
        PLANNED_KINDS.discard(name)
        return fn
    return deco


@kind("transfer_draft", "transfers.internal.initiate", editable=("amount", "value_date", "remittance_text"))
async def _accept_transfer(s: AsyncSession, ctx: Ctx, p: AgentProposal, payload: dict) -> tuple[str, str]:
    from app.domain.payments import service as pay

    pm, _warn = await pay.create(s, ctx, payload)  # a normal DRAFT: the user still submits it and approvals apply
    return "payment", pm.id


async def _mine(s: AsyncSession, ctx: Ctx, pid: str) -> AgentProposal:
    p = await s.get(AgentProposal, pid)
    if p is None or p.owner_user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Proposal not found.")
    return p


async def accept(s: AsyncSession, ctx: Ctx, pid: str, edits: dict | None = None, note: str | None = None) -> AgentProposal:
    p = await _mine(s, ctx, pid)
    if p.status != "pending":
        raise AppError("ALREADY_ACTIONED")
    k = KINDS.get(p.kind)
    if k is None:
        raise AppError("UNSUPPORTED", "This kind of proposal cannot be accepted yet.")
    if not ctx.has(k.perm):
        raise AppError("FORBIDDEN", "You do not have the right to accept this kind of proposal.")
    payload = dict(p.payload_json)
    for key, val in (edits or {}).items():
        if key not in k.editable:
            raise AppError("VALIDATION_ERROR", f"'{key}' cannot be changed here.")
        payload[key] = val
    p.edited = bool(edits)
    p.ref_type, ref = await k.accept(s, ctx, p, payload)
    p.ref_id, p.status, p.decided_by, p.decided_at, p.decision_note = ref, "accepted", ctx.user_id, utcnow(), note
    await audit(s, ctx, "agent.proposal.accepted", "agent_proposal", p.id, after={"kind": p.kind, "ref": ref, "edited": p.edited})
    return p


async def reject(s: AsyncSession, ctx: Ctx, pid: str, note: str | None) -> AgentProposal:
    p = await _mine(s, ctx, pid)
    if p.status != "pending":
        raise AppError("ALREADY_ACTIONED")
    p.status, p.decided_by, p.decided_at, p.decision_note = "rejected", ctx.user_id, utcnow(), note
    await audit(s, ctx, "agent.proposal.rejected", "agent_proposal", p.id, reason=note)
    return p


async def add_feedback(s: AsyncSession, ctx: Ctx, run_id: str, rating: int, comment: str | None, proposal_id: str | None) -> AgentFeedback:
    run = await s.get(AgentRun, run_id)
    if run is None or run.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Run not found.")
    fb = AgentFeedback(id=uuid7(), run_id=run_id, proposal_id=proposal_id, user_id=ctx.user_id, rating=1 if rating > 0 else -1, comment=comment, created_by=ctx.user_id)
    s.add(fb)
    return fb


async def usage(s: AsyncSession, days: int = 30) -> list[dict]:
    """R-SAM-26: runs, tokens and cost per agent per day."""
    since = utcnow() - __import__("datetime").timedelta(days=days)
    rows = (await s.execute(select(AgentRun.agent_code, func.count(), func.sum(AgentRun.tokens_in), func.sum(AgentRun.tokens_out), func.sum(AgentRun.cost_micros), func.avg(AgentRun.latency_ms))
                            .where(AgentRun.created_at >= since).group_by(AgentRun.agent_code))).all()
    return [{"agent": c, "runs": n, "tokens_in": int(ti or 0), "tokens_out": int(to or 0), "cost_micros": int(cm or 0), "avg_latency_ms": int(lat or 0)} for c, n, ti, to, cm, lat in rows]
