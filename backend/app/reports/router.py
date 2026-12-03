"""Report catalogue API (SPEC_ENHANCEMENTS RPT2-01..14): catalogue, run (screen/CSV/Excel/PDF/JSON), run history, compare, and the semantic layer for the designer and agents.
Client users use /reports/*; bank staff use /sam/reports/* with their own permission."""
from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require, require_bo
from app.core.errors import AppError
from app.core.types import uuid7
from app.domain.exports import service as ex
from app.models.platform import ReportRun
from app.reports import runner
from app.semantic import engine

router = APIRouter(tags=["report-catalogue"])
FORMATS = ("json", "csv", "xlsx", "pdf")
STORE_ROWS = 2000


class RunIn(BaseModel):
    variant: str = "summary"
    params: dict = Field(default_factory=dict)
    format: str = "json"


def _catalog(ctx: Ctx, q: str | None, category: str | None) -> dict:
    items = runner.visible(ctx)
    if category:
        items = [r for r in items if r["category"] == category]
    if q:
        items = [r for r in items if q.lower() in r["name"].lower() or q.lower() in r["id"].lower()]
    cats = sorted({r["category"] for r in runner.visible(ctx)})
    return {"categories": cats, "items": [{"id": r["id"], "name": r["name"], "category": r["category"], "variants": list(r["variants"]), "status": r["status"],
                                           "parameters": r.get("parameters", []), "note": r.get("note"), "schedulable": r["schedulable"], "formats": r["formats"]} for r in items]}


async def _dataset(res: dict) -> ex.Dataset:
    cols = [ex.Col(c["key"], c["label"], "right" if c["kind"] in ("money", "int", "ratio") else "left", c["kind"] if c["kind"] in ("money", "int") else "text") for c in res["columns"]]

    async def gen():  # noqa: ANN202
        for r in res["rows"]:
            yield r

    return ex.Dataset(res["report"]["name"], cols, gen(), sum_cols=[c["key"] for c in res["columns"] if c["kind"] == "money"], meta=res["report"])


async def _run(db: AsyncSession, ctx: Ctx, rid: str, body: RunIn):  # noqa: ANN202
    if body.format not in FORMATS:
        raise AppError("VALIDATION_ERROR", f"Format must be one of {', '.join(FORMATS)}.")
    t0 = time.perf_counter()
    res = await runner.run(db, ctx, rid, body.variant, body.params)
    ms = int((time.perf_counter() - t0) * 1000)
    run_id = None
    if ctx.company_id:  # RPT2-08: keep the run so it can be repeated and compared
        run_id = uuid7()
        db.add(ReportRun(id=run_id, company_id=ctx.company_id, report_key=rid, variant=body.variant, status="done", params_json=body.params, generated_by=ctx.user_id,
                         result_json={"columns": res["columns"], "rows": res["rows"][:STORE_ROWS], "totals": res["totals"], "row_count": len(res["rows"]), "duration_ms": ms, "format": body.format}, created_by=ctx.user_id))
    await audit(db, ctx, "report.run", "report", rid, after={"variant": body.variant, "params": body.params, "rows": len(res["rows"]), "format": body.format})
    if body.format == "json":
        return {**res, "run_id": run_id, "duration_ms": ms}
    if res["status"] == "no_source":
        raise AppError("VALIDATION_ERROR", res["note"])
    ext, ctype, writer = ex.WRITERS[body.format]

    async def _noop(_n: int) -> None:
        return None

    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / f"{rid}.{ext}"
        await writer(path, await _dataset(res), {"subtotals": False}, _noop)
        data = path.read_bytes()
    return Response(data, media_type=ctype, headers={"Content-Disposition": f'attachment; filename="{rid}-{body.variant}.{ext}"', "X-Run-Id": run_id or ""})


# ---- client ---------------------------------------------------------------------------------------------------------------------------
@router.get("/reports/catalog")
async def client_catalog(q: str | None = None, category: str | None = None, ctx: Ctx = Depends(require("reports.view"))):
    return _catalog(ctx, q, category)


@router.post("/reports/{rid}/run")
async def client_run(rid: str, body: RunIn, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _run(db, ctx, rid, body)


# ---- bank staff -----------------------------------------------------------------------------------------------------------------------
@router.get("/sam/reports/catalog")
async def sam_catalog(q: str | None = None, category: str | None = None, ctx: Ctx = Depends(require_bo("bo.ops.view"))):
    return _catalog(ctx, q, category)


@router.post("/sam/reports/{rid}/run")
async def sam_run(rid: str, body: RunIn, ctx: Ctx = Depends(require_bo("bo.ops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await _run(db, ctx, rid, body)


# ---- run history and compare (RPT2-08) ---------------------------------------------------------------------------------------------------
@router.get("/report-runs")
async def run_list(report_id: str | None = None, limit: int = Query(50, le=200), ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(ReportRun).where(ReportRun.company_id.in_(ctx.company_ids), ReportRun.generated_by == ctx.user_id).order_by(ReportRun.created_at.desc()).limit(limit)
    if report_id:
        q = q.where(ReportRun.report_key == report_id)
    rows = (await db.scalars(q)).all()
    return {"items": [{"id": r.id, "report_id": r.report_key, "variant": r.variant, "params": r.params_json, "rows": (r.result_json or {}).get("row_count"), "duration_ms": (r.result_json or {}).get("duration_ms"),
                       "at": r.created_at.isoformat()} for r in rows]}


@router.get("/report-runs/{run_id}")
async def run_get(run_id: str, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ReportRun, run_id)
    if r.generated_by != ctx.user_id:
        raise AppError("NOT_FOUND")
    return {"id": r.id, "report_id": r.report_key, "variant": r.variant, "params": r.params_json, **(r.result_json or {})}


@router.post("/report-runs/{run_id}/rerun")
async def run_again(run_id: str, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    """Runs the same report with the same parameters again, against today's data."""
    r = await get_scoped(db, ctx, ReportRun, run_id)
    if r.generated_by != ctx.user_id:
        raise AppError("NOT_FOUND")
    return await _run(db, ctx, r.report_key, RunIn(variant=r.variant, params=r.params_json))


def _key(row: dict, cols: list[dict]) -> tuple:
    return tuple(str(row.get(c["key"], "")) for c in cols if c["kind"] == "text")


@router.post("/report-runs/{run_id}/compare/{other_id}")
async def compare(run_id: str, other_id: str, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Row and total differences between two runs of the same report. Rows are matched on their text columns."""
    a, b = await get_scoped(db, ctx, ReportRun, run_id), await get_scoped(db, ctx, ReportRun, other_id)
    if a.generated_by != ctx.user_id or b.generated_by != ctx.user_id:
        raise AppError("NOT_FOUND")
    if (a.report_key, a.variant) != (b.report_key, b.variant):
        raise AppError("VALIDATION_ERROR", "Choose two runs of the same report and variant.")
    ra, rb = a.result_json or {}, b.result_json or {}
    cols = ra.get("columns", [])
    num = [c["key"] for c in cols if c["kind"] != "text"]
    ia, ib = {_key(r, cols): r for r in ra.get("rows", [])}, {_key(r, cols): r for r in rb.get("rows", [])}
    changed: list[dict[str, Any]] = []
    for k in ia.keys() & ib.keys():
        diffs = {n: {"from": ia[k].get(n), "to": ib[k].get(n)} for n in num if str(ia[k].get(n)) != str(ib[k].get(n))}
        if diffs:
            changed.append({"key": list(k), "changes": diffs})
    tot = {n: {"from": ra.get("totals", {}).get(n), "to": rb.get("totals", {}).get(n)} for n in set(ra.get("totals", {})) | set(rb.get("totals", {})) if ra.get("totals", {}).get(n) != rb.get("totals", {}).get(n)}
    return {"report_id": a.report_key, "rows_added": len(ib.keys() - ia.keys()), "rows_removed": len(ia.keys() - ib.keys()), "rows_changed": len(changed), "changed": changed[:200],
            "added": [list(k) for k in list(ib.keys() - ia.keys())[:100]], "removed": [list(k) for k in list(ia.keys() - ib.keys())[:100]], "totals_changed": tot}


# ---- semantic layer ---------------------------------------------------------------------------------------------------------------------
class SemQuery(BaseModel):
    model: str
    dimensions: list[str] = Field(default_factory=list, max_length=6)
    measures: list[str] = Field(min_length=1, max_length=10)
    filters: dict = Field(default_factory=dict)
    date_from: str | None = None
    date_to: str | None = None
    sort: str | None = None
    desc: bool = True
    limit: int = Field(default=1000, ge=1, le=10000)


@router.get("/semantic/models")
async def sem_models(ctx: Ctx = Depends(require("reports.build"))):
    return {"items": [m for m in engine.describe() if ctx.is_bank or not m["bank_only"]]}


@router.post("/semantic/query")
async def sem_query(body: SemQuery, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    """Ad hoc query for the designer, dashboard widgets and agents. Names are checked against the models; the row-level scope is always added."""
    res = await engine.query(db, ctx, body.model, body.dimensions, body.measures, body.filters, body.date_from, body.date_to, body.sort, body.desc, body.limit)
    await audit(db, ctx, "semantic.query", "semantic_model", body.model, after={"dimensions": body.dimensions, "measures": body.measures, "filters": body.filters})
    return res
