"""EventPort (SAM-122..126): the one way a module records what happened.

`publish()` adds a `biz_event` row in the caller's own transaction, so the event exists if and only if the write does. Work that must not block the writer (search indexing, the live
stream) runs after the commit, in its own session; a failure there is recorded in `event_delivery_retry` and retried by BJ-33. `audit()` calls `publish_from_audit()`, so every
existing write path is covered without being touched."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import event as sa_event, select
from sqlalchemy.orm import Session

from app.core.types import utcnow, uuid7
from app.models.bank_admin import BizEvent, EventDeliveryRetry

log = logging.getLogger("etreasury.events.store")
CATALOG_FILE = Path(__file__).with_name("catalog.yaml")
ACTOR_TYPES = {"client": "client_user", "bank": "staff", "system": "system", "agent": "agent"}
REQUIRED = ("owner", "sensitivity", "retention", "timeline", "aliases")
SENSITIVITY = ("public", "internal", "confidential", "restricted")
RETENTION = ("short", "standard", "long", "permanent")


# ---- catalogue ---------------------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    return (yaml.safe_load(CATALOG_FILE.read_text(encoding="utf-8")) or {}).get("families", {})


@lru_cache(maxsize=1)
def _alias_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for fam, spec in catalog().items():
        out[fam] = fam
        for a in spec.get("aliases", []):
            out[a] = fam
    return out


def validate() -> list[str]:
    """Problems in the catalogue, in plain words. Called at startup; a non-empty list stops the app outside dev."""
    bad: list[str] = []
    seen: dict[str, str] = {}
    for fam, spec in catalog().items():
        for k in REQUIRED:
            if k not in spec:
                bad.append(f"Event family {fam} has no {k}.")
        if spec.get("sensitivity") not in SENSITIVITY:
            bad.append(f"Event family {fam} has an unknown sensitivity {spec.get('sensitivity')!r}.")
        if spec.get("retention") not in RETENTION:
            bad.append(f"Event family {fam} has an unknown retention class {spec.get('retention')!r}.")
        for a in [fam, *spec.get("aliases", [])]:
            if a in seen and seen[a] != fam:
                bad.append(f"The prefix {a} is claimed by both {seen[a]} and {fam}.")
            seen[a] = fam
    return bad


def classify(action: str) -> tuple[str, str]:
    """Map an audit action such as 'ent.grant_changed' to its catalogued type ('entitlement.grant_changed') and family."""
    head, _, rest = (action or "").partition(".")
    fam = _alias_map().get(head)
    if fam is None:
        return f"system.{action.replace('.', '_')}" if action else "system.unknown", "system"
    return (f"{fam}.{rest}" if rest else f"{fam}.event"), fam


def timeline_families() -> list[str]:
    return [f for f, s in catalog().items() if s.get("timeline")]


def sensitivity_of(type_: str) -> str:
    return catalog().get(type_.partition(".")[0], {}).get("sensitivity", "internal")


# ---- subscribers (after commit, own session) ----------------------------------------------------------------------------------------
Subscriber = Callable[[Any, dict], Awaitable[None]]
SUBSCRIBERS: dict[str, Subscriber] = {}
_TASKS: set[asyncio.Task] = set()
LIVE: set[asyncio.Queue] = set()
RECENT: deque = deque(maxlen=500)  # the stream replays from here so a screen that opens late still has something to show


def subscriber(name: str):  # noqa: ANN201
    def deco(fn: Subscriber) -> Subscriber:
        SUBSCRIBERS[name] = fn
        return fn
    return deco


def _brief(ev: BizEvent) -> dict:
    return {"id": ev.id, "type": ev.type, "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None, "company_id": ev.company_id, "actor_type": ev.actor_type,
            "actor_id": ev.actor_id, "subject_type": ev.subject_type, "subject_id": ev.subject_id, "channel": ev.channel, "risk_score": ev.risk_score, "session_id": ev.session_id}


def _after_commit(session: Session) -> None:
    pending: list[dict] = session.info.pop("events_after_commit", [])
    if not pending:
        return
    for b in pending:
        RECENT.append(b)
        for q in list(LIVE):
            try:
                q.put_nowait(b)
            except asyncio.QueueFull:
                pass
    try:
        t = asyncio.get_running_loop().create_task(_deliver(pending))
    except RuntimeError:  # no loop (seed scripts): the indexer rebuilds on next start instead
        return
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


def _on_rollback(session: Session) -> None:
    session.info.pop("events_after_commit", None)


sa_event.listen(Session, "after_commit", _after_commit)
sa_event.listen(Session, "after_soft_rollback", lambda session, previous: _on_rollback(session))


async def _deliver(briefs: list[dict]) -> None:
    from app.core.db import write_session

    for name, fn in list(SUBSCRIBERS.items()):
        for b in briefs:
            try:
                async with write_session() as s:
                    await fn(s, b)
            except Exception as e:  # noqa: BLE001  (SAM-125: a subscriber never blocks or fails the writer)
                log.warning("subscriber %s failed on %s: %s", name, b["id"], e)
                try:
                    async with write_session() as s:
                        s.add(EventDeliveryRetry(id=uuid7(), event_id=b["id"], subscriber=name, last_error=str(e)[:400]))
                except Exception:  # noqa: BLE001
                    log.exception("could not record the failed delivery")


async def drain() -> None:
    """Wait for outstanding after-commit work. Tests and shutdown use this."""
    while True:
        live = [t for t in _TASKS if not t.done()]
        if not live:
            return
        await asyncio.gather(*live, return_exceptions=True)
        await asyncio.sleep(0)  # let the done-callbacks run, otherwise finished tasks stay in the set and this loop never yields


# ---- publish ------------------------------------------------------------------------------------------------------------------------------
_HOLDING: dict[str, str | None] = {}


async def _holding_of(s, company_id: str | None) -> str | None:  # noqa: ANN001
    if not company_id:
        return None
    if company_id not in _HOLDING:
        from app.models.identity import Company

        _HOLDING[company_id] = await s.scalar(select(Company.holding_company_id).where(Company.id == company_id))
    return _HOLDING[company_id]


async def publish(s, type_: str, *, ctx: Any = None, actor_type: str | None = None, actor_id: str | None = None, on_behalf_of: str | None = None,  # noqa: ANN001
                  company_id: str | None = None, subject_type: str | None = None, subject_id: str | None = None, channel: str | None = None,
                  risk_score: int | None = None, payload: dict | None = None, occurred_at=None, source: str = "live",  # noqa: ANN001
                  correlation_id: str | None = None, causation_id: str | None = None, event_id: str | None = None) -> BizEvent:
    """Record one event in the caller's transaction. `type_` must belong to a catalogued family (anything else is filed under `system`)."""
    fam = type_.partition(".")[0]
    if fam not in catalog():
        type_, fam = classify(type_)
    cid = company_id or (getattr(ctx, "company_id", None) if ctx else None)
    at = occurred_at or utcnow()
    ev = BizEvent(
        id=event_id or uuid7(), occurred_at=at, recorded_at=utcnow(), type=type_[:64],
        actor_type=actor_type or ACTOR_TYPES.get(getattr(ctx, "actor_type", None) or "system", "system"),
        actor_id=actor_id or (getattr(ctx, "user_id", None) if ctx else None), on_behalf_of=on_behalf_of or (getattr(ctx, "impersonated_by", None) if ctx else None),
        company_id=cid, holding_company_id=await _holding_of(s, cid), subject_type=subject_type, subject_id=str(subject_id) if subject_id else None,
        channel=channel or ("sam" if getattr(ctx, "actor_type", None) == "bank" else "web"), session_id=getattr(ctx, "session_id", None) if ctx else None,
        device_id=getattr(ctx, "device_id", None) if ctx else None, ip=getattr(ctx, "ip", None) if ctx else None, risk_score=risk_score, payload_json=payload or {},
        correlation_id=correlation_id or (getattr(ctx, "trace_id", None) if ctx else None), causation_id=causation_id, source=source,
    )
    s.add(ev)
    if source == "live":
        s.sync_session.info.setdefault("events_after_commit", []).append(_brief(ev))
    return ev


async def publish_from_audit(s, a: Any, ctx: Any = None) -> BizEvent:  # noqa: ANN001
    """SAM-122: every audit() call also records exactly one catalogued event. `a` is the AuditEvent just added."""
    type_, fam = classify(a.action)
    return await publish(s, type_, ctx=ctx, actor_type=ACTOR_TYPES.get(a.actor_type or "system", "system"), actor_id=a.actor_user_id, on_behalf_of=a.impersonated_by,
                         company_id=a.company_id, subject_type=a.object_type, subject_id=a.object_id, occurred_at=a.occurred_at, event_id=a.id,
                         payload={"action": a.action, "outcome": a.outcome, "reason": a.reason, "audit_seq": a.seq, **({"after": a.after_json} if a.after_json and len(str(a.after_json)) < 1500 else {})},
                         correlation_id=getattr(ctx, "trace_id", None) if ctx else None)
