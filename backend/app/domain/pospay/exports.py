"""Export sources for positive pay reports (RPT-06 / PP-08)."""
from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx
from app.domain.exports.service import Col, Dataset, register_source
from app.domain.pospay import router as r


async def pospay_source(s: AsyncSession, ctx: Ctx, filters: dict, options: dict) -> Dataset:
    rtype = options.get("report", "issued")
    rep = await r.pp_report(rtype, filters.get("account_id"), filters.get("date_from"), filters.get("date_to"), 20000, ctx, s)
    cols = [Col(c, c.replace("_", " ").title(), "right" if c == "amount" else "left", "money" if c == "amount" else "text") for c in rep["columns"]]

    async def rows() -> AsyncIterator[dict]:
        for it in rep["items"]:
            yield it

    return Dataset(f"Positive pay - {rtype}", cols, rows(), sum_cols=["amount"] if "amount" in rep["columns"] else [])


register_source("positive_pay", "pospay.view", pospay_source)
