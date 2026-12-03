"""Export centre endpoints (SPEC 9.1 REPORTS: /export-jobs, export templates)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core.audit import audit
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.exports import service as svc
from app.models.platform import ExportJob, ExportTemplate

router = APIRouter(tags=["exports"])
SOURCE_MODULES = ["app.domain.pospay.exports", "app.domain.payments.exports", "app.domain.reports.exports", "app.domain.exports.statement_writers", "app.domain.audit_exports"]


def load_sources() -> None:
    """Modules register their export sources/formats on import (added phase by phase)."""
    import importlib

    for m in SOURCE_MODULES:
        try:
            importlib.import_module(m)
        except ModuleNotFoundError as e:
            if not (e.name and m.startswith(e.name)):  # only skip modules that are not built yet
                raise


load_sources()


class ExportIn(BaseModel):
    source: str
    format: str = "csv"
    filters: dict = {}
    options: dict = {}


@router.get("/export-meta")
async def export_meta(ctx: Ctx = Depends(require("exports.run"))):
    return {"sources": [{"key": k, "permission": p, "available": ctx.has(p)} for k, (p, _f) in svc.SOURCES.items()],
            "formats": [{"key": k, "extension": e, "content_type": c} for k, (e, c, _w) in svc.WRITERS.items()],
            "group_by": ["date", "account", "bai", "counterparty", "rail", "bai_group", "status"]}


@router.post("/export-jobs")
async def create_export(body: ExportIn, request: Request, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.source not in svc.SOURCES:
        raise AppError("VALIDATION_ERROR", f"Unknown export source '{body.source}'.")
    if body.format not in svc.WRITERS:
        raise AppError("VALIDATION_ERROR", f"Unknown export format '{body.format}'.")
    perm = svc.SOURCES[body.source][0]
    ctx.need(perm)
    if body.source == "transactions":
        d = body.filters.get("date") or {}
        full = not d or d.get("preset") in ("last_3_years", "last_5_years", "last_7_years", "last_2_years") or (d.get("from") and d["from"] < f"{ctx_year(ctx) - 1}-01-01")
        if full:  # AUTH-03: exporting full transaction history needs step-up MFA
            await auth.require_step_up(db, request, ctx, "export_full_history", {"source": body.source})
    job = ExportJob(id=uuid7(), company_id=ctx.company_id, user_id=ctx.user_id, source=body.source, filters_json=body.filters, options_json=body.options, format=body.format,
                    status="queued", created_by=ctx.user_id)
    db.add(job)
    await audit(db, ctx, "export.requested", "export_job", job.id, after={"source": body.source, "format": body.format, "filters": body.filters})
    await db.flush()
    jid = job.id
    await db.commit()  # the runner reads the job in its own session
    asyncio.get_running_loop().create_task(svc.run_export(jid))
    return {"id": jid, "status": "queued"}


def ctx_year(ctx: Ctx) -> int:
    from app.core.clock import clock

    return clock.today().year


@router.get("/export-jobs")
async def list_exports(limit: int = Query(50, le=200), ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ExportJob).where(ExportJob.user_id == ctx.user_id).order_by(ExportJob.created_at.desc()).limit(limit))).all()
    return {"items": [to_dict(r, exclude={"file_key"}) for r in rows]}


@router.get("/export-jobs/{job_id}")
async def get_export(job_id: str, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    j = await db.get(ExportJob, job_id)
    if j is None or j.user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    return to_dict(j, exclude={"file_key"})


@router.get("/export-jobs/{job_id}/download")
async def download_export(job_id: str, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    j = await db.get(ExportJob, job_id)
    if j is None or j.user_id != ctx.user_id or j.status != "done" or not j.file_key:
        raise AppError("NOT_FOUND", "This export is not ready or has expired.")
    await audit(db, ctx, "export.downloaded", "export_job", j.id)
    ext, ctype, _ = svc.WRITERS[j.format]
    return FileResponse(settings.data_dir / j.file_key, media_type=ctype, filename=j.filename or f"export.{ext}")


@router.delete("/export-jobs/{job_id}")
async def delete_export(job_id: str, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    j = await db.get(ExportJob, job_id)
    if j is None or j.user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    if j.file_key:
        (settings.data_dir / j.file_key).unlink(missing_ok=True)
    await db.delete(j)
    return {"ok": True}


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    config: dict


@router.get("/export-templates")
async def templates(ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ExportTemplate).where(ExportTemplate.user_id == ctx.user_id).order_by(ExportTemplate.name))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.post("/export-templates")
async def save_template(body: TemplateIn, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = ExportTemplate(id=uuid7(), company_id=ctx.company_id, user_id=ctx.user_id, name=body.name, config_json=body.config, created_by=ctx.user_id)
    db.add(r)
    return to_dict(r)


@router.delete("/export-templates/{tid}")
async def delete_template(tid: str, ctx: Ctx = Depends(require("exports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(ExportTemplate, tid)
    if r is None or r.user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(r)
    return {"ok": True}


_ = settings
