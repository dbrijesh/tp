"""Copilot act mode (SAM-309, 310): the copilot drafts a plan, a person approves the plan, and each step then goes through the normal maker-checker flow it belongs to.
The person who approves the plan is the maker of every step, so the second person is still needed for anything that needs one."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calendar_admin import service as cal
from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.gov34 import CopilotPlan
from app.policy import configcore
from app.retention import params33 as pm
from app.retention import service as rt

# kind -> (label, weight, needed fields). Weights add up to the plan score; nothing here runs on its own.
KINDS = {
    "param_draft": ("Draft a parameter change", 15, ("key", "value")),
    "cutoff_extension": ("Extend a cut-off", 25, ("rail", "minutes", "reason")),
    "retention_run": ("Request a real retention run", 40, ()),
}
BANDS = ((60, "high"), (30, "medium"), (0, "low"))


def parse(text: str) -> list[dict]:
    """A small, rule-based reader for plain requests. It only builds steps from kinds above; anything it does not understand gives an empty plan."""
    t = text.lower()
    steps: list[dict] = []
    m = re.search(r"extend (?:the )?(\w+) cut-?off by (\d+) ?min", t)
    if m:
        steps.append({"kind": "cutoff_extension", "rail": m.group(1).upper(), "minutes": int(m.group(2)), "reason": text.strip()[:200]})
    m = re.search(r"set (?:parameter )?([a-z0-9_.]+) to ([\w.]+)", t)
    if m and m.group(1) in pm.registry():
        steps.append({"kind": "param_draft", "key": m.group(1), "value": m.group(2)})
    if "retention run" in t or "run retention" in t:
        steps.append({"kind": "retention_run"})
    return steps


def validate(steps: list[dict]) -> list[dict]:
    if not steps:
        raise AppError("VALIDATION_ERROR", "The plan has no steps I can run. Say what to change, for example: extend the ACH cut-off by 30 minutes.")
    if len(steps) > 10:
        raise AppError("VALIDATION_ERROR", "A plan has at most ten steps.")
    out = []
    for i, st in enumerate(steps, 1):
        k = st.get("kind")
        if k not in KINDS:
            raise AppError("VALIDATION_ERROR", f"Step {i}: a step is one of: {', '.join(KINDS)}.")
        missing = [f for f in KINDS[k][2] if st.get(f) in (None, "")]
        if missing:
            raise AppError("VALIDATION_ERROR", f"Step {i}: add {', '.join(missing)}.")
        if k == "param_draft":
            pm.check(st["key"], st["value"])  # raises a plain error for an unknown key or a bad value
        out.append({**{f: st[f] for f in KINDS[k][2]}, "kind": k, "label": KINDS[k][0], "status": "planned", "result": None})
    return out


def score(steps: list[dict]) -> tuple[int, str, list[dict]]:
    total = sum(KINDS[s["kind"]][1] for s in steps)
    band = next(b for lim, b in BANDS if total >= lim)
    return total, band, [{"id": s["kind"], "label": s["label"], "weight": KINDS[s["kind"]][1]} for s in steps]


async def draft(s: AsyncSession, ctx, text: str, steps: list[dict] | None) -> CopilotPlan:  # noqa: ANN001
    st = validate(steps if steps else parse(text))
    total, band, reasons = score(st)
    p = CopilotPlan(requested_by=ctx.user_id, text=text.strip()[:500], steps_json=st, score=total, band=band, reasons_json=reasons)
    s.add(p)
    await s.flush()
    await audit(s, ctx, "copilot.plan_drafted", "copilot_plan", p.id, after={"steps": [x["kind"] for x in st], "band": band}, reason=text.strip()[:200])
    return p


async def decide(s: AsyncSession, ctx, plan_id: str, approve: bool, note: str | None) -> CopilotPlan:  # noqa: ANN001
    p = await s.get(CopilotPlan, plan_id)
    if p is None:
        raise AppError("NOT_FOUND", "There is no plan with that id.")
    if p.status != "draft":
        raise AppError("INVALID_STATE", "This plan has already been decided.")
    p.decided_at, p.note = utcnow(), (note or "")[:300] or None
    if not approve:
        p.status = "rejected"
        await audit(s, ctx, "copilot.plan_rejected", "copilot_plan", p.id, reason=note or "Rejected")
        return p
    p.approved_by, p.status = ctx.user_id, "running"
    await audit(s, ctx, "copilot.plan_approved", "copilot_plan", p.id, after={"band": p.band}, reason=note or "Approved")
    done = []
    for st in p.steps_json:
        st = dict(st)
        try:
            st["result"] = await _run(s, ctx, st)
            st["status"] = "waiting for checker" if st["result"].get("needs_checker") else "done"
        except AppError as e:
            st["status"], st["result"] = "failed", {"error": e.message}
        done.append(st)
    p.steps_json = done
    p.status = "failed" if any(x["status"] == "failed" for x in done) else "done"
    await audit(s, ctx, "copilot.plan_ran", "copilot_plan", p.id, after={"status": p.status, "steps": [x["status"] for x in done]})
    return p


async def _run(s: AsyncSession, ctx, st: dict) -> dict:  # noqa: ANN001
    k = st["kind"]
    if k == "param_draft":
        v = pm.check(st["key"], st["value"])
        ver = await configcore.propose(s, ctx, pm.KIND, st["key"], {"value": v}, "From a copilot plan", name=pm.registry()[st["key"]]["label"])
        return {"version": ver.n, "needs_checker": True}
    if k == "cutoff_extension":
        r = await cal.extend(s, ctx, st["rail"], int(st["minutes"]), st["reason"], st.get("company_id"))
        return {"id": r["id"], "needs_checker": bool(r["needs_approval"])}
    run = await rt.request_run(s, ctx, "real", None, "copilot")
    return {"id": run.id, "needs_checker": True}


async def listing(s: AsyncSession, mine: str | None = None) -> list[CopilotPlan]:
    q = select(CopilotPlan).order_by(CopilotPlan.created_at.desc()).limit(100)
    if mine:
        q = q.where(CopilotPlan.requested_by == mine)
    return list((await s.scalars(q)).all())
