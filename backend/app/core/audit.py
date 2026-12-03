"""Append-only, hash-chained audit trail (SPEC 6.4)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import utcnow, uuid7
from app.models.platform import AuditEvent

GENESIS = "0" * 64


def _jsonable(v: Any) -> Any:
    if v is None:
        return None
    return json.loads(json.dumps(v, default=lambda o: str(o) if isinstance(o, (Decimal, datetime)) else repr(o), sort_keys=True))


def compute_hash(prev_hash: str, row: dict) -> str:
    payload = json.dumps(row, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256((prev_hash + payload).encode()).hexdigest()


def _row_payload(e: AuditEvent) -> dict:
    return {
        "id": e.id, "seq": e.seq, "occurred_at": e.occurred_at.strftime("%Y-%m-%dT%H:%M:%S.%f") if hasattr(e.occurred_at, "strftime") else str(e.occurred_at),
        "company_id": e.company_id, "actor_user_id": e.actor_user_id, "actor_type": e.actor_type, "impersonated_by": e.impersonated_by,
        "action": e.action, "object_type": e.object_type, "object_id": e.object_id, "before": e.before_json, "after": e.after_json,
        "outcome": e.outcome, "reason": e.reason,
    }


async def audit(
    s: AsyncSession, ctx: Any | None, action: str, object_type: str | None = None, object_id: str | None = None,
    before: Any = None, after: Any = None, outcome: str = "success", reason: str | None = None,
    company_id: str | None = None, actor_type: str | None = None, actor_user_id: str | None = None,
) -> AuditEvent:
    """Append an audit row inside the caller's transaction. Writers are serialised by the write lock, so seq is safe."""
    last = (await s.execute(select(AuditEvent.seq, AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1))).first()
    seq = (last[0] + 1) if last else 1
    prev = last[1] if last else GENESIS
    ev = AuditEvent(
        id=uuid7(), seq=seq, occurred_at=utcnow(),
        company_id=company_id or (getattr(ctx, "company_id", None) if ctx else None),
        actor_user_id=actor_user_id or (getattr(ctx, "user_id", None) if ctx else None),
        actor_type=actor_type or (getattr(ctx, "actor_type", None) if ctx else None) or "system",
        impersonated_by=getattr(ctx, "impersonated_by", None) if ctx else None,
        ip=getattr(ctx, "ip", None) if ctx else None, user_agent=(getattr(ctx, "user_agent", None) or "")[:300] if ctx else None,
        device_id=getattr(ctx, "device_id", None) if ctx else None, session_id=getattr(ctx, "session_id", None) if ctx else None,
        action=action, object_type=object_type, object_id=str(object_id) if object_id else None,
        before_json=_jsonable(before), after_json=_jsonable(after), outcome=outcome, reason=reason, prev_hash=prev, hash="",
    )
    ev.occurred_at = utcnow().replace(microsecond=(utcnow().microsecond // 1000) * 1000)
    ev.hash = compute_hash(prev, _row_payload(ev))
    s.add(ev)
    from app.events.port import publish_from_audit  # SAM-122: one catalogued business event per audit entry, in the same transaction

    await publish_from_audit(s, ev, ctx)
    return ev


async def verify_chain(s: AsyncSession, limit: int | None = None) -> dict:
    """Walk the chain; returns first broken sequence (tampering detection)."""
    prev = GENESIS
    count = 0
    last_seq = 0
    while True:  # keyset pages so a long chain never loads into memory at once
        rows = (await s.scalars(select(AuditEvent).where(AuditEvent.seq > last_seq).order_by(AuditEvent.seq).limit(5000))).all()
        if not rows:
            break
        for e in rows:
            if e.seq != last_seq + 1 and last_seq:
                return {"valid": False, "checked": count, "broken_at_seq": last_seq + 1, "event_id": None, "reason": "missing row"}
            if e.prev_hash != prev or compute_hash(prev, _row_payload(e)) != e.hash:
                return {"valid": False, "checked": count, "broken_at_seq": e.seq, "event_id": e.id}
            prev = e.hash
            last_seq = e.seq
            count += 1
        if limit and count >= limit:
            break
    return {"valid": True, "checked": count, "broken_at_seq": None}
