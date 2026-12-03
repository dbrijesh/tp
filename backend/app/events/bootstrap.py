"""Startup work for the bank admin foundations: validate the catalogues, register the scorers, seed the policies, backfill the event store and build the search index when it is empty."""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger("etreasury.bankadmin")


def validate_catalogues() -> None:
    from app.events import port
    from app.policy import store
    from app.risk import port as risk

    bad = port.validate() + risk.validate() + store.validate_files()
    if bad:
        raise RuntimeError("Bank admin catalogues are invalid: " + "; ".join(bad[:10]))


async def run(s: AsyncSession) -> dict:
    from app.events import backfill, search as sidx
    from app.policy import store
    from app.risk import port as risk

    validate_catalogues()
    out: dict = {"policies": await store.seed(s), "scorers": await risk.seed_inventory(s)}
    out["backfill"] = await backfill.run(s)
    from app.hierarchy import service as hier

    out["hierarchy_nodes"] = await hier.sync_from_companies(s)  # SAM-176: the tree starts from the companies and holdings that already exist
    if not (await s.scalar(text("SELECT COUNT(*) FROM search_ref"))):
        out["indexed"] = await sidx.rebuild(s)
    log.info("bank admin foundations ready: %s", out)
    return out
