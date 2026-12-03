"""SAM seed: Class of Service versions from cos.yaml. Validates the product and CoS catalogues first so a bad edit fails at startup."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.sam import admin


async def seed(s: AsyncSession) -> dict:
    bad = admin.validate_catalogue()
    if bad:
        raise RuntimeError("SAM catalogue is invalid: " + "; ".join(bad[:8]))
    return {**await admin.seed(s), "products": len(admin.products())}
