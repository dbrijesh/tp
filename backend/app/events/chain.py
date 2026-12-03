"""Immutable audit chain (SAM-329..333). The chain itself already exists (app.core.audit: each entry hashes the one before it). This module adds what the spec asks on top:
database triggers that refuse UPDATE and DELETE (migration 0008), signed seals over ranges, and a verifier that names the first broken sequence number."""
from __future__ import annotations

import hashlib
import hmac

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import GENESIS, _row_payload, compute_hash
from app.core.config import settings
from app.core.types import utcnow, uuid7
from app.models.bank_admin import AuditSeal
from app.models.platform import AuditEvent


def _key() -> bytes:
    return (getattr(settings, "secret_key", None) or "dev-key").encode()


def _sign(seal_hash: str) -> str:
    return hmac.new(_key(), seal_hash.encode(), hashlib.sha256).hexdigest()


async def verify(s: AsyncSession, seq_from: int = 1, seq_to: int | None = None) -> dict:
    """Walk the chain between two sequence numbers. The entry before `seq_from` is trusted as the starting point, so a verify of a recent range is quick;
    a full verify starts at the genesis hash. Returns the first sequence that fails and why."""
    prev = GENESIS
    if seq_from > 1:
        prev = (await s.scalar(select(AuditEvent.hash).where(AuditEvent.seq == seq_from - 1))) or GENESIS
    last, checked = seq_from - 1, 0
    while True:
        q = select(AuditEvent).where(AuditEvent.seq > last).order_by(AuditEvent.seq).limit(5000)
        if seq_to:
            q = q.where(AuditEvent.seq <= seq_to)
        rows = (await s.scalars(q)).all()
        if not rows:
            break
        for e in rows:
            if e.seq != last + 1:
                return {"valid": False, "checked": checked, "broken_at_seq": last + 1, "reason": "An entry is missing from the chain."}
            if e.prev_hash != prev:
                return {"valid": False, "checked": checked, "broken_at_seq": e.seq, "reason": "The link to the previous entry does not match."}
            if compute_hash(prev, _row_payload(e)) != e.hash:
                return {"valid": False, "checked": checked, "broken_at_seq": e.seq, "reason": "The entry was changed after it was written."}
            prev, last, checked = e.hash, e.seq, checked + 1
    seals = await verify_seals(s)
    if not seals["valid"]:
        return {"valid": False, "checked": checked, "broken_at_seq": seals["broken_at_seq"], "reason": seals["reason"]}
    return {"valid": True, "checked": checked, "broken_at_seq": None, "last_seq": last, "seals_checked": seals["checked"]}


async def seal(s: AsyncSession, by: str | None = None) -> AuditSeal | None:
    """SAM-331: seal everything written since the last seal. The seal hash covers the range's last entry hash and the previous seal, so seals form their own chain."""
    prev = (await s.scalars(select(AuditSeal).order_by(AuditSeal.to_seq.desc()).limit(1))).first()
    start = (prev.to_seq + 1) if prev else 1
    top = await s.scalar(select(func.max(AuditEvent.seq)))
    if not top or top < start:
        return None
    rng = await verify(s, start, top)
    if not rng["valid"]:
        raise ValueError(f"The audit chain is broken at entry {rng['broken_at_seq']}, so it cannot be sealed. {rng.get('reason', '')}")
    root = await s.scalar(select(AuditEvent.hash).where(AuditEvent.seq == top))
    prev_hash = prev.seal_hash if prev else GENESIS
    h = hashlib.sha256(f"{prev_hash}|{start}|{top}|{root}".encode()).hexdigest()
    row = AuditSeal(id=uuid7(), from_seq=start, to_seq=top, entries=top - start + 1, root_hash=root, prev_seal_hash=prev_hash, seal_hash=h, signature=_sign(h), sealed_at=utcnow(), sealed_by=by)
    s.add(row)
    return row


async def verify_seals(s: AsyncSession) -> dict:
    prev, checked = GENESIS, 0
    for sl in (await s.scalars(select(AuditSeal).order_by(AuditSeal.to_seq))).all():
        root = await s.scalar(select(AuditEvent.hash).where(AuditEvent.seq == sl.to_seq))
        h = hashlib.sha256(f"{prev}|{sl.from_seq}|{sl.to_seq}|{sl.root_hash}".encode()).hexdigest()
        if sl.prev_seal_hash != prev or sl.seal_hash != h or not hmac.compare_digest(sl.signature, _sign(h)):
            return {"valid": False, "checked": checked, "broken_at_seq": sl.to_seq, "reason": "A seal does not match its signature or the seal before it."}
        if root != sl.root_hash:
            return {"valid": False, "checked": checked, "broken_at_seq": sl.to_seq, "reason": "The chain no longer matches the seal made over it."}
        prev, checked = sl.seal_hash, checked + 1
    return {"valid": True, "checked": checked, "broken_at_seq": None}
