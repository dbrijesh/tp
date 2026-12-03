"""Feature flags (SPEC_BANK_ADMIN 6.3, SAM-279..284). A flag is a versioned definition (config core, kind `flag`) plus a little runtime state (kill, rollout stage, pause).
`is_on` is cheap: it reads the definitions once a minute and counts evaluations in memory; BJ-42 writes the counts."""
from __future__ import annotations

import hashlib
import re
import time
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.models.bank_admin import ConfigObject
from app.models.gov33 import FlagEval, FlagEvent, FlagState
from app.models.identity import Company, LoginEvent
from app.policy import configcore

KIND = "flag"
TYPES = ("boolean", "variant", "percentage")
configcore.register_schema(KIND, {"key": str, "description": str, "owner": str, "type": str, "expires_on": str, "rules": list, "stages": list, "health": dict, "default": object})  # `default` can be a bool, a number or a variant name, so it is not typed
TARGETS = ("institution", "segment", "tier", "pilot", "company", "role")
_COUNTS: dict[tuple[str, str], list[int]] = {}  # (flag, day) -> [evaluations, on]
_CACHE: dict[str, Any] = {"at": 0.0, "defs": None, "state": None}
CACHE_SECONDS = 60


@lru_cache(maxsize=1)
def seed() -> dict[str, dict]:
    d = yaml.safe_load((Path(__file__).resolve().parent / "flags.yaml").read_text(encoding="utf-8"))
    return {f["key"]: f for f in d["flags"]}


def validate(d: dict) -> dict:
    if not d.get("key") or not re.fullmatch(r"[a-z][a-z0-9_]{2,58}", d["key"]):
        raise AppError("VALIDATION_ERROR", "Give the flag a key in lower case, such as new_cash_layout.")
    if not d.get("owner"):
        raise AppError("VALIDATION_ERROR", "Every flag needs an owner.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d.get("expires_on") or "")):
        raise AppError("VALIDATION_ERROR", "Every flag needs an expiry date, written like 2027-06-30.")
    if d.get("type", "boolean") not in TYPES:
        raise AppError("VALIDATION_ERROR", f"A flag type is one of: {', '.join(TYPES)}.")
    for r in [*(d.get("rules") or []), *(d.get("stages") or [])]:
        bad = set(r.get("when") or {}) - set(TARGETS)
        if bad:
            raise AppError("VALIDATION_ERROR", f"A flag can target {', '.join(TARGETS)}. '{sorted(bad)[0]}' is not one of them.")
        if "percent" in r and not 0 <= int(r["percent"]) <= 100:
            raise AppError("VALIDATION_ERROR", "A percentage is between 0 and 100.")
    for st in d.get("stages") or []:
        if not st.get("name"):
            raise AppError("VALIDATION_ERROR", "Name every rollout stage.")
    h = d.get("health")
    if h and (h.get("measure") not in MEASURES or not isinstance(h.get("threshold"), (int, float))):
        raise AppError("VALIDATION_ERROR", f"A health measure is one of: {', '.join(MEASURES)}, with a number as the threshold.")
    return {"type": "boolean", "default": False, "rules": [], "stages": [], "description": "", **d}


async def definitions(s: AsyncSession) -> dict[str, dict]:
    out = {k: dict(v) for k, v in seed().items()}
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == KIND))).all():
        body = await configcore.get(s, KIND, o.key)
        if body:
            out[o.key] = {**body, "key": o.key}
    return out


async def states(s: AsyncSession) -> dict[str, FlagState]:
    return {r.key: r for r in (await s.scalars(select(FlagState))).all()}


async def _load(s: AsyncSession) -> tuple[dict, dict]:
    if _CACHE["defs"] is None or time.monotonic() - _CACHE["at"] > CACHE_SECONDS:
        _CACHE.update(at=time.monotonic(), defs=await definitions(s), state={k: (v.killed, v.stage, v.paused) for k, v in (await states(s)).items()})
    return _CACHE["defs"], _CACHE["state"]


def refresh() -> None:
    """Forget what was read, so a change shows at once in this process."""
    _CACHE.update(at=0.0, defs=None, state=None)


def _pct(key: str, company_id: str | None) -> int:
    """A stable 0..99 per company and flag, so a company stays in or out as the percentage grows."""
    return int(hashlib.sha256(f"{key}:{company_id or ''}".encode()).hexdigest()[:8], 16) % 100


def _match(when: dict | None, facts: dict) -> bool:
    for k, want in (when or {}).items():
        have = facts.get(k)
        have = have if isinstance(have, (list, set, tuple)) else [have]
        if not set(want if isinstance(want, list) else [want]) & set(have):
            return False
    return True


def _hit(r: dict, key: str, facts: dict) -> bool:
    return _match(r.get("when"), facts) and ("percent" not in r or _pct(key, facts.get("company_id")) < int(r["percent"]))


def facts_for(company: Company | None, role: str | None = None) -> dict:
    st = (company.settings_json or {}) if company else {}
    return {"company_id": company.id if company else None, "segment": company.segment if company else None, "tier": company.tier if company else None, "company": company.id if company else None,
            "pilot": st.get("pilot_groups") or [], "institution": st.get("institution") or "main", "role": role}


def decide(d: dict, killed: bool, stage: int, facts: dict) -> Any:
    """What a flag says for these facts: the kill switch first, then a running rollout, then the rules, then the default."""
    default = d.get("default", False)
    if killed:
        return False if d.get("type", "boolean") == "boolean" else default
    stages = d.get("stages") or []
    if stage >= 0 and stages:
        if stage >= len(stages):
            return True
        return any(_hit(x, d["key"], facts) for x in stages[: stage + 1])  # a company in an earlier stage stays in
    for r in d.get("rules") or []:
        if _hit(r, d["key"], facts):
            return r.get("value", True)
    return default


async def is_on(s: AsyncSession, key: str, ctx: Any = None, *, company: Company | None = None) -> bool:
    """SAM-281: the one way to ask. Unknown flags are off. Each call is counted for the stale flag report."""
    defs, st = await _load(s)
    d = defs.get(key)
    if d is None:
        return False
    co = company if company is not None else getattr(ctx, "company", None)
    killed, stage, _ = st.get(key, (False, -1, False))
    v = decide(d, killed, stage, facts_for(co, getattr(getattr(ctx, "user", None), "staff_role", None)))
    c = _COUNTS.setdefault((key, utcnow().date().isoformat()), [0, 0])
    c[0] += 1
    c[1] += 1 if v else 0
    return bool(v)


async def evaluate_all(s: AsyncSession, ctx: Any) -> dict[str, Any]:
    defs, _ = await _load(s)
    return {k: await is_on(s, k, ctx) for k in sorted(defs)}


async def flush_counts(s: AsyncSession) -> int:
    n = 0
    for (key, day), (total, on) in list(_COUNTS.items()):
        row = await s.scalar(select(FlagEval).where(FlagEval.key == key, FlagEval.day == day))
        if row is None:
            s.add(FlagEval(key=key, day=day, n=total, on_n=on))
        else:
            row.n, row.on_n = row.n + total, row.on_n + on
        _COUNTS.pop((key, day), None)
        n += 1
    return n


async def _state(s: AsyncSession, key: str) -> FlagState:
    r = await s.scalar(select(FlagState).where(FlagState.key == key))
    if r is None:
        r = FlagState(key=key)
        s.add(r)
        await s.flush()
    return r


def _event(s: AsyncSession, key: str, action: str, ctx: Any, reason: str | None, detail: dict | None = None) -> None:
    s.add(FlagEvent(key=key, action=action, reason=reason, detail_json=detail or {}, actor_id=getattr(ctx, "user_id", None)))


async def _need(s: AsyncSession, key: str) -> dict:
    d = (await definitions(s)).get(key)
    if d is None:
        raise AppError("NOT_FOUND", "That flag does not exist.")
    return d


async def kill(s: AsyncSession, ctx: Any, key: str, reason: str) -> FlagState:
    """SAM-282: off everywhere at once. No checker is needed; the entry is written and the owner is named in it."""
    if len((reason or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why you are turning this flag off.")
    d = await _need(s, key)
    st = await _state(s, key)
    st.killed, st.killed_reason = True, reason
    _event(s, key, "kill", ctx, reason)
    await audit(s, ctx, "flag.killed", "flag", key, after={"owner": d.get("owner"), "priority": "high"}, reason=reason)
    refresh()
    return st


async def restore(s: AsyncSession, ctx: Any, key: str, reason: str) -> FlagState:
    await _need(s, key)
    st = await _state(s, key)
    st.killed, st.killed_reason = False, None
    _event(s, key, "restore", ctx, reason)
    await audit(s, ctx, "flag.restored", "flag", key, reason=reason or "Turned back on")
    refresh()
    return st


async def start_rollout(s: AsyncSession, ctx: Any, key: str) -> FlagState:
    d = await _need(s, key)
    if not d.get("stages"):
        raise AppError("VALIDATION_ERROR", "This flag has no rollout stages.")
    st = await _state(s, key)
    st.stage, st.stage_since, st.paused, st.paused_reason = 0, utcnow(), False, None
    _event(s, key, "stage", ctx, "Rollout started", {"stage": 0, "name": d["stages"][0]["name"]})
    await audit(s, ctx, "flag.stage_changed", "flag", key, after={"stage": 0}, reason="Rollout started")
    refresh()
    return st


async def pause(s: AsyncSession, ctx: Any, key: str, reason: str) -> FlagState:
    st = await _state(s, key)
    st.paused, st.paused_reason = True, reason
    _event(s, key, "pause", ctx, reason)
    await audit(s, ctx, "flag.paused", "flag", key, reason=reason or "Paused")
    return st


async def resume(s: AsyncSession, ctx: Any, key: str) -> FlagState:
    st = await _state(s, key)
    st.paused, st.paused_reason, st.stage_since = False, None, utcnow()
    _event(s, key, "resume", ctx, None)
    await audit(s, ctx, "flag.resumed", "flag", key, reason="Resumed")
    return st


async def _failed_signins_1h(s: AsyncSession) -> float:
    since = utcnow() - timedelta(hours=1)
    return float(await s.scalar(select(func.count()).select_from(LoginEvent).where(LoginEvent.at >= since, LoginEvent.outcome.in_(("failed", "locked", "bad_password", "bad_mfa")))) or 0)


async def _failed_payments_1d(s: AsyncSession) -> float:
    from app.models.payments import Payment

    since = utcnow() - timedelta(days=1)
    return float(await s.scalar(select(func.count()).select_from(Payment).where(Payment.created_at >= since, Payment.status.in_(("REJECTED_BY_BANK", "FORMAT_REJECTED")))) or 0)


MEASURES = {"failed_signins_1h": _failed_signins_1h, "failed_payments_1d": _failed_payments_1d}


async def advance(s: AsyncSession, ctx: Any = None) -> dict:
    """SAM-280: move running rollouts on after their hold, and pause one whose health measure is over its threshold. Safe to run every few minutes."""
    moved, paused = [], []
    defs = await definitions(s)
    now = utcnow()
    for st in (await s.scalars(select(FlagState).where(FlagState.stage >= 0, FlagState.killed.is_(False), FlagState.paused.is_(False)))).all():
        d = defs.get(st.key)
        if not d or not d.get("stages") or st.stage >= len(d["stages"]):
            continue
        h = d.get("health")
        if h:
            val = await MEASURES[h["measure"]](s)
            if val > h["threshold"]:
                st.paused, st.paused_reason = True, f"{h['measure']} was {val:g}, over {h['threshold']:g}"
                _event(s, st.key, "auto_pause", ctx, st.paused_reason, {"stage": st.stage, "value": val})
                await audit(s, ctx, "flag.paused", "flag", st.key, after={"stage": st.stage, "value": val}, reason=st.paused_reason, actor_type="system")
                paused.append(st.key)
                continue
        if st.stage_since and now >= st.stage_since + timedelta(hours=int(d["stages"][st.stage].get("hold_hours", 24))):
            st.stage, st.stage_since = st.stage + 1, now
            name = d["stages"][st.stage]["name"] if st.stage < len(d["stages"]) else "Everyone"
            _event(s, st.key, "stage", ctx, "Hold finished", {"stage": st.stage, "name": name})
            await audit(s, ctx, "flag.stage_changed", "flag", st.key, after={"stage": st.stage, "name": name}, reason="Hold finished", actor_type="system")
            moved.append(st.key)
    refresh()
    return {"moved": moved, "paused": paused}


async def stale(s: AsyncSession, today: str | None = None) -> list[dict]:
    """SAM-281: flags past their expiry, or not evaluated for 30 days."""
    today = today or utcnow().date().isoformat()
    since = (utcnow().date() - timedelta(days=30)).isoformat()
    seen = {k: n for k, n in (await s.execute(select(FlagEval.key, func.sum(FlagEval.n)).where(FlagEval.day >= since).group_by(FlagEval.key))).all()}
    out = []
    for k, d in sorted((await definitions(s)).items()):
        why = []
        if str(d.get("expires_on") or "9999") < today:
            why.append(f"Expired on {d['expires_on']}")
        if not seen.get(k):
            why.append("Not used in 30 days")
        if why:
            out.append({"key": k, "owner": d.get("owner"), "expires_on": d.get("expires_on"), "why": why, "evaluations_30d": int(seen.get(k) or 0)})
    return out
