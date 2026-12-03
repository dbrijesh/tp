"""SAM-124: copy existing history into the event store so company timelines are complete from day one. Idempotent: each source row maps to one deterministic event id."""
from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.port import classify
from app.models.bank_admin import BizEvent

NS = uuid.UUID("5a0b7c1e-2f4d-4b6a-9c3e-0d1f2a3b4c5d")
BATCH = 2000


def _det(kind: str, row_id: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{row_id}"))


async def backfill_audit(s: AsyncSession) -> int:
    """Audit entries use their own id as the event id, which is also what live publishing does, so a row is never copied twice."""
    from app.models.platform import AuditEvent

    n = 0
    while True:
        rows = (await s.scalars(select(AuditEvent).where(~select(BizEvent.id).where(BizEvent.id == AuditEvent.id).exists()).order_by(AuditEvent.seq).limit(BATCH))).all()
        if not rows:
            return n
        for a in rows:
            t, _ = classify(a.action)
            s.add(BizEvent(id=a.id, occurred_at=a.occurred_at, recorded_at=a.occurred_at, type=t[:64], actor_type={"client": "client_user", "bank": "staff"}.get(a.actor_type, "system"),
                           actor_id=a.actor_user_id, on_behalf_of=a.impersonated_by, company_id=a.company_id, subject_type=a.object_type, subject_id=a.object_id, channel="sam" if a.actor_type == "bank" else "web",
                           session_id=a.session_id, device_id=a.device_id, ip=a.ip, source="backfill", payload_json={"action": a.action, "outcome": a.outcome, "reason": a.reason, "audit_seq": a.seq}))
            n += 1
        await s.flush()


async def backfill_other(s: AsyncSession) -> int:
    """entitlement_change, config_change, job_run and data_access_event rows that never went through audit()."""
    from app.models.ent2 import DataAccessEvent, EntitlementChange
    from app.models.fileops import ConfigChange, JobRun

    have = {r[0] for r in (await s.execute(select(BizEvent.id).where(BizEvent.source == "backfill", BizEvent.type.in_(("entitlement.change_recorded", "config.change_recorded", "file.job_run", "case.data_access"))))).all()}
    n = 0
    for model, fam_type, kind in ((EntitlementChange, "entitlement.change_recorded", "entitlement_change"), (ConfigChange, "config.change_recorded", "config_change"),
                                  (JobRun, "file.job_run", "job_run"), (DataAccessEvent, "case.data_access", "data_access_event")):
        for r in (await s.scalars(select(model))).all():
            eid = _det(kind, r.id)
            if eid in have:
                continue
            s.add(BizEvent(id=eid, occurred_at=getattr(r, "started_at", None) or r.created_at, recorded_at=r.created_at, type=fam_type, actor_type="staff" if kind != "job_run" else "system",
                           actor_id=getattr(r, "maker_id", None) or getattr(r, "requested_by", None) or getattr(r, "staff_user_id", None) or r.created_by, company_id=getattr(r, "company_id", None),
                           subject_type=kind, subject_id=r.id, source="backfill",
                           payload_json={"summary": getattr(r, "summary", None) or getattr(r, "resource", None) or getattr(r, "job_code", None), "status": getattr(r, "status", None)}))
            n += 1
    await s.flush()
    return n


async def run(s: AsyncSession) -> dict[str, int]:
    return {"audit": await backfill_audit(s), "other": await backfill_other(s)}


async def event_count(s: AsyncSession) -> int:
    return (await s.scalar(text("SELECT COUNT(*) FROM biz_event"))) or 0
