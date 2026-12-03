"""Export source: any report-library report or saved builder definition can be exported in every format (RPT-06)."""
from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx
from app.core.errors import AppError
from app.domain.exports.service import Col, Dataset, register_source
from app.domain.reports import builder, library


async def report_source(s: AsyncSession, ctx: Ctx, filters: dict, options: dict) -> Dataset:
    if options.get("builder"):
        res = await builder.run(s, ctx, options["builder"])
    else:
        if not options.get("report"):
            raise AppError("VALIDATION_ERROR", "Choose a report.")
        res = await library.run_report(s, ctx, options["report"], options.get("variant", "summary"), filters)
    cols = [Col(c["key"], c["label"], "right" if c["kind"] in ("money", "int") else "left", c["kind"] if c["kind"] in ("money", "int") else "text") for c in res["columns"]]

    async def rows() -> AsyncIterator[dict]:
        for r in res["rows"]:
            yield r

    title = res.get("header", {}).get("report") or "Report"
    return Dataset(title, cols, rows(), meta=res.get("header", {}))


register_source("report", "reports.run", report_source)
