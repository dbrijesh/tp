"""Versioned configuration core (SAM-137..140). One store for every configurable thing added by the bank admin spec (policies aside, which have their own tests): parameters, calendars, products,
price plans, alert definitions, retention rules, runbooks, flags.

States: draft, in_review, approved, scheduled, active, superseded, rolled_back. A different person must approve a draft before it can be activated (maker and checker). Reads can be
effective-dated: `get(kind, key, as_of)` returns whatever was active at that moment, so simulations and audits can replay any past date."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.bank_admin import ConfigObject, ConfigVersion

STATES = ("draft", "in_review", "approved", "scheduled", "active", "superseded", "rolled_back")
SCHEMAS: dict[str, dict[str, type]] = {}  # kind -> {field: type}; later phases register theirs so the body is validated on write


def register_schema(kind: str, fields: dict[str, type]) -> None:
    SCHEMAS[kind] = fields


def _validate(kind: str, body: dict) -> None:
    sch = SCHEMAS.get(kind)
    if not isinstance(body, dict):
        raise AppError("VALIDATION_ERROR", "A configuration body must be an object.")
    if sch:
        for k, t in sch.items():
            if k in body and body[k] is not None and not isinstance(body[k], t):
                raise AppError("VALIDATION_ERROR", f"{kind}: {k} must be {t.__name__}.")
        extra = set(body) - set(sch)
        if extra:
            raise AppError("VALIDATION_ERROR", f"{kind}: unknown field {sorted(extra)[0]}.")


async def _object(s: AsyncSession, kind: str, key: str, create: bool = False, name: str | None = None) -> ConfigObject | None:
    o = await s.scalar(select(ConfigObject).where(ConfigObject.kind == kind, ConfigObject.key == key))
    if o is None and create:
        o = ConfigObject(id=uuid7(), kind=kind, key=key, name=name or key)
        s.add(o)
        await s.flush()
    return o


async def propose(s: AsyncSession, ctx: Any, kind: str, key: str, body: dict, comment: str | None = None, name: str | None = None) -> ConfigVersion:
    """Create a draft version. Nothing is active until someone else approves and activates it."""
    _validate(kind, body)
    o = await _object(s, kind, key, True, name)
    n = (await s.scalar(select(func.max(ConfigVersion.n)).where(ConfigVersion.object_id == o.id)) or 0) + 1
    v = ConfigVersion(id=uuid7(), object_id=o.id, n=n, state="draft", body_json=body, maker_id=getattr(ctx, "user_id", None), comment=comment)
    s.add(v)
    await audit(s, ctx, "config.version_proposed", "config_object", o.id, after={"kind": kind, "key": key, "version": n}, reason=comment)
    return v


async def _get_version(s: AsyncSession, kind: str, key: str, n: int) -> tuple[ConfigObject, ConfigVersion]:
    o = await _object(s, kind, key)
    v = await s.scalar(select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.n == n)) if o else None
    if v is None:
        raise AppError("NOT_FOUND", "That configuration version does not exist.")
    return o, v


async def submit(s: AsyncSession, ctx: Any, kind: str, key: str, n: int) -> ConfigVersion:
    o, v = await _get_version(s, kind, key, n)
    if v.state != "draft":
        raise AppError("INVALID_STATE", f"Only a draft can be sent for review. This one is {v.state.replace('_', ' ')}.")
    v.state = "in_review"
    await audit(s, ctx, "config.version_submitted", "config_object", o.id, after={"kind": kind, "key": key, "version": n})
    return v


async def approve(s: AsyncSession, ctx: Any, kind: str, key: str, n: int, reason: str | None = None) -> ConfigVersion:
    o, v = await _get_version(s, kind, key, n)
    if v.state != "in_review":
        raise AppError("INVALID_STATE", "Only a version in review can be approved.")
    if v.maker_id and v.maker_id == getattr(ctx, "user_id", None):
        raise AppError("FORBIDDEN", "You made this change, so someone else has to approve it.")
    v.state = "approved"
    v.checkers_json = [*v.checkers_json, {"user_id": ctx.user_id, "at": utcnow().isoformat(), "reason": reason}]
    await audit(s, ctx, "config.version_approved", "config_object", o.id, after={"kind": kind, "key": key, "version": n}, reason=reason)
    return v


async def activate(s: AsyncSession, ctx: Any, kind: str, key: str, n: int, effective_at: datetime | None = None) -> ConfigVersion:
    """SAM-137: an approved version becomes active now, or `scheduled` if the effective time is in the future (the daily job flips it)."""
    o, v = await _get_version(s, kind, key, n)
    if v.state not in ("approved", "scheduled"):
        raise AppError("INVALID_STATE", "Only an approved version can be activated.")
    when = effective_at or utcnow()
    if when > utcnow():
        v.state, v.effective_at = "scheduled", when
        await audit(s, ctx, "config.version_scheduled", "config_object", o.id, after={"kind": kind, "key": key, "version": n, "effective_at": when.isoformat()})
        return v
    await _make_active(s, o, v, when)
    await audit(s, ctx, "config.version_activated", "config_object", o.id, after={"kind": kind, "key": key, "version": n})
    return v


async def _make_active(s: AsyncSession, o: ConfigObject, v: ConfigVersion, when: datetime) -> None:
    for old in (await s.scalars(select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.state == "active", ConfigVersion.id != v.id))).all():
        old.state, old.ended_at = "superseded", when
    v.state, v.effective_at = "active", when


async def activate_due(s: AsyncSession) -> int:
    """Flip scheduled versions whose time has come. Called by the daily job."""
    n = 0
    for v in (await s.scalars(select(ConfigVersion).where(ConfigVersion.state == "scheduled", ConfigVersion.effective_at <= utcnow()))).all():
        o = await s.get(ConfigObject, v.object_id)
        await _make_active(s, o, v, v.effective_at)
        n += 1
    return n


async def rollback(s: AsyncSession, ctx: Any, kind: str, key: str, reason: str) -> ConfigVersion:
    """SAM-280: put the previous active version back. The version being replaced is marked rolled_back, and the one restored becomes active again."""
    o = await _object(s, kind, key)
    cur = await s.scalar(select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.state == "active")) if o else None
    if cur is None:
        raise AppError("NOT_FOUND", "Nothing is active to roll back.")
    prev = await s.scalar(select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.n < cur.n, ConfigVersion.state.in_(("superseded", "rolled_back"))).order_by(ConfigVersion.n.desc()).limit(1))
    if prev is None:
        raise AppError("NOT_FOUND", "There is no earlier version to go back to.")
    now = utcnow()
    cur.state, cur.ended_at = "rolled_back", now
    prev.state, prev.effective_at, prev.ended_at = "active", now, None
    await audit(s, ctx, "config.version_rolled_back", "config_object", o.id, before={"version": cur.n}, after={"kind": kind, "key": key, "version": prev.n}, reason=reason)
    return prev


async def get(s: AsyncSession, kind: str, key: str, as_of: datetime | None = None) -> dict | None:
    """SAM-139: the body that was active at `as_of` (default now), or None."""
    o = await _object(s, kind, key)
    if o is None:
        return None
    at = as_of or utcnow()
    q = select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.effective_at.is_not(None), ConfigVersion.effective_at <= at,
                                    ConfigVersion.state.in_(("active", "superseded", "rolled_back")))
    for v in (await s.scalars(q.order_by(ConfigVersion.effective_at.desc()))).all():
        if v.ended_at is None or v.ended_at > at:
            return v.body_json
    return None


async def versions(s: AsyncSession, kind: str, key: str) -> list[ConfigVersion]:
    o = await _object(s, kind, key)
    return list((await s.scalars(select(ConfigVersion).where(ConfigVersion.object_id == o.id).order_by(ConfigVersion.n.desc()))).all()) if o else []


# ---- SAM-138 diff ---------------------------------------------------------------------------------------------------------------------------
def diff(a: Any, b: Any, path: str = "") -> list[dict]:
    """Structural diff between two bodies: [{path, change: added|removed|changed, before, after}]."""
    out: list[dict] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            p = f"{path}.{k}" if path else k
            if k not in a:
                out.append({"path": p, "change": "added", "before": None, "after": b[k]})
            elif k not in b:
                out.append({"path": p, "change": "removed", "before": a[k], "after": None})
            else:
                out += diff(a[k], b[k], p)
    elif isinstance(a, list) and isinstance(b, list) and a != b:
        if len(a) == len(b):
            for i, (x, y) in enumerate(zip(a, b, strict=True)):
                out += diff(x, y, f"{path}[{i}]")
        else:
            out.append({"path": path, "change": "changed", "before": a, "after": b})
    elif a != b:
        out.append({"path": path or "(value)", "change": "changed", "before": a, "after": b})
    return out


def summarise(changes: list[dict]) -> str:
    """A readable one-line summary for the side-by-side compare screen."""
    if not changes:
        return "No differences."
    c = {k: sum(1 for x in changes if x["change"] == k) for k in ("added", "removed", "changed")}
    parts = [f"{n} {k}" for k, n in c.items() if n]
    first = changes[0]
    return f"{', '.join(parts)}. First: {first['path']} {first['change']}."
