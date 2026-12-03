"""Seven-layer rights resolution (SPEC_ENHANCEMENTS 7.0): institution -> product -> class of service -> holding company -> company -> roles -> user grants.
Layers 5-7 live in the entitlement engine; this module reports blockers from layers 1-4 (see app.sam.admin)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import User


async def layer_blockers(s: AsyncSession, user: User, perm: str) -> list[tuple[str, str]]:
    from app.sam import admin

    return await admin.layer_blocker_list(s, user, perm)
