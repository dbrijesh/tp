"""Bank staff notices (SAM home, ops queues). One notice per dedupe key per day."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.types import uuid7
from app.models.fileops import StaffNotice


async def notify_staff(s: AsyncSession, kind: str, title: str, body: str | None = None, link: str | None = None, severity: str = "warning", team: str = "FileOps",
                       dedupe_key: str | None = None) -> StaffNotice | None:
    key = f"{dedupe_key}:{clock.today().isoformat()}" if dedupe_key else None
    if key and await s.scalar(select(StaffNotice.id).where(StaffNotice.dedupe_key == key)):
        return None
    n = StaffNotice(id=uuid7(), kind=kind, severity=severity, title=title[:200], body=(body or "")[:400] or None, link=link, team=team, dedupe_key=key)
    s.add(n)
    return n
