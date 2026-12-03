"""Maker-checker configuration governance (SPEC_ENHANCEMENTS FOPS-29, SAM-34, SAM-104..110): every change is versioned with a diff, has an effective date, can be rolled back
and is reviewed by a checker. High-risk areas need two checkers and cannot be approved by someone in the maker's team."""
from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.fileops import ConfigChange, Interface, JobDef, Layout, LayoutVersion

HIGH_RISK_AREAS = {"cutoff", "limit", "layout", "txn_mapping", "security_policy", "cos_limit"}
APPLIERS: dict[str, Callable[[AsyncSession, ConfigChange, bool], Awaitable[None]]] = {}


def applier(area: str):  # noqa: ANN201
    def deco(fn):  # noqa: ANN001, ANN202
        APPLIERS[area] = fn
        return fn
    return deco


def risk_for(area: str, before: dict, after: dict) -> str:
    if area in HIGH_RISK_AREAS:
        return "high"
    if area == "workflow":
        return "medium"  # a workflow can send files to partners
    if area in ("interface", "schedule") and (before.get("schedule") != after.get("schedule") or before.get("layout") != after.get("layout") or before.get("sla") != after.get("sla")):
        return "medium"
    return "low"


def diff(before: dict, after: dict, prefix: str = "") -> list[dict]:
    out = []
    for k in sorted(set(before) | set(after)):
        b, a = before.get(k), after.get(k)
        if isinstance(b, dict) and isinstance(a, dict):
            out += diff(b, a, f"{prefix}{k}.")
        elif b != a:
            out.append({"path": f"{prefix}{k}", "before": b, "after": a})
    return out


async def propose(s: AsyncSession, ctx, area: str, object_type: str, object_key: str, summary: str, before: dict, after: dict, *, effective_at: str | None = None,
                  emergency: bool = False, change_set_id: str | None = None) -> ConfigChange:
    from app.sam import freeze  # late import: freeze windows live with the SAM configuration module
    await freeze.assert_open(s, area, emergency)
    if effective_at and effective_at < clock.today().isoformat():
        raise AppError("VALIDATION_ERROR", "The effective date cannot be in the past.")
    risk = risk_for(area, before, after)
    ch = ConfigChange(id=uuid7(), area=area, object_type=object_type, object_key=object_key, summary=summary[:300], before_json=before, after_json=after, risk=risk,
                      required_approvals=2 if risk == "high" else 1, approvals_json=[], status="pending", maker_id=ctx.user_id, maker_team=getattr(ctx.user, "staff_role", None),
                      effective_at=effective_at, change_set_id=change_set_id, emergency=emergency, created_by=ctx.user_id)
    ch.review_json = {"diff": diff(before, after), "risk": risk}
    s.add(ch)
    await audit(s, ctx, f"config.{area}.proposed", object_type, object_key, before=None, after={"summary": summary, "risk": risk})
    await s.flush()
    return ch


async def decide(s: AsyncSession, ctx, ch: ConfigChange, approve: bool, reason: str | None) -> ConfigChange:
    if ch.status != "pending":
        raise AppError("ALREADY_ACTIONED")
    if ch.maker_id == ctx.user_id:
        raise AppError("SELF_APPROVAL", "A different person must approve this change.")
    if ch.risk == "high" and ch.maker_team and getattr(ctx.user, "staff_role", None) == ch.maker_team:
        raise AppError("FORBIDDEN", "This is a high-risk change. Someone outside the maker's team must approve it.")
    if any(a["user_id"] == ctx.user_id for a in ch.approvals_json):
        raise AppError("ALREADY_ACTIONED")
    ch.approvals_json = [*ch.approvals_json, {"user_id": ctx.user_id, "approve": approve, "reason": reason, "at": utcnow().isoformat()}]
    if not approve:
        ch.status = "rejected"
        await audit(s, ctx, f"config.{ch.area}.rejected", ch.object_type, ch.object_key, reason=reason)
        return ch
    if len([a for a in ch.approvals_json if a["approve"]]) < ch.required_approvals:
        return ch  # waiting for the second checker
    if ch.effective_at and ch.effective_at > clock.today().isoformat():
        ch.status = "scheduled"
    else:
        await activate(s, ctx, ch)
    await audit(s, ctx, f"config.{ch.area}.approved", ch.object_type, ch.object_key, after={"summary": ch.summary, "status": ch.status})
    return ch


async def activate(s: AsyncSession, ctx, ch: ConfigChange) -> None:
    fn = APPLIERS.get(ch.area)
    if fn is None:
        raise AppError("UNSUPPORTED", f"No handler is registered for configuration area '{ch.area}'.")
    await fn(s, ch, False)
    ch.status = "applied"


async def rollback(s: AsyncSession, ctx, ch: ConfigChange) -> ConfigChange:
    """Roll back an applied change by applying its `before` value as a new, already-approved change record."""
    if ch.status != "applied":
        raise AppError("INVALID_TRANSITION", "Only an applied change can be rolled back.")
    await APPLIERS[ch.area](s, ch, True)
    ch.status = "rolled_back"
    await audit(s, ctx, f"config.{ch.area}.rolled_back", ch.object_type, ch.object_key)
    return ch


async def apply_due(s: AsyncSession) -> int:
    """Activate scheduled changes whose effective date has arrived (daily job)."""
    today = clock.today().isoformat()
    rows = (await s.scalars(select(ConfigChange).where(ConfigChange.status == "scheduled", ConfigChange.effective_at <= today))).all()
    for ch in rows:
        await APPLIERS[ch.area](s, ch, False)
        ch.status = "applied"
    return len(rows)


# ---- FileOps appliers ------------------------------------------------------------------------------------------------------
@applier("interface")
async def _apply_interface(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    row = await s.scalar(select(Interface).where(Interface.code == ch.object_key))
    if row is None:
        raise AppError("NOT_FOUND")
    new = ch.before_json if back else ch.after_json
    row.config_history_json = [*row.config_history_json, {"version": row.version, "config": copy.deepcopy(row.config_json), "at": utcnow().isoformat(), "change_id": ch.id}][-20:]
    row.config_json = copy.deepcopy(new)
    row.version += 1
    row.effective_from = date.today().isoformat() if not ch.effective_at else ch.effective_at
    sched = new.get("schedule")
    jd = await s.scalar(select(JobDef).where(JobDef.code == ch.object_key))
    if jd and sched:
        jd.schedule_json = sched


@applier("layout")
async def _apply_layout(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    lay = await s.scalar(select(Layout).where(Layout.code == ch.object_key))
    if lay is None:
        lay = Layout(id=uuid7(), code=ch.object_key, name=ch.after_json.get("name", ch.object_key), kind=ch.after_json.get("kind", "fixed"), current_version=0)
        s.add(lay)
        await s.flush()
    definition = ch.before_json if back and ch.before_json else ch.after_json
    lay.current_version += 1
    s.add(LayoutVersion(id=uuid7(), layout_id=lay.id, layout_version=lay.current_version, definition_json=definition, status="active"))


@applier("backfill")
async def _apply_backfill(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    """Approved backfill: mark the date range for replay. The scheduler (or an operator) re-runs the interface for each date."""
    if back:
        return
    from app.fileops import service
    for _d in ch.after_json.get("dates", []):
        await service.run_now(s, ch.object_key, ch.maker_id)
