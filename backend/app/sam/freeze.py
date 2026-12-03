"""Freeze windows (SAM-106): during a freeze only emergency changes are allowed. Filled in with the SAM configuration module; until then nothing is frozen."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


async def assert_open(s: AsyncSession, area: str, emergency: bool) -> None:
    return None
