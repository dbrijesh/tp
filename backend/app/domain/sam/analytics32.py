"""Self-service analytics for the bank (SPEC_BANK_ADMIN 5.2): prebuilt dashboards, the SQL sandbox, query audit, saved queries and promotion requests."""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import dashboards as dash
from app.analytics import sandbox as sbx
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.domain.sam.foundations import staff_scope
from app.models.engage32 import SandboxQuery, SavedQuery
from app.models.identity import Company, User

router = APIRouter(tags=["analytics"])


@router.get("/sam/analytics/dashboards")
async def dashboards(ctx: Ctx = Depends(require_bo("bo.analytics.view"))):
    return {"items": [{"id": d["id"], "name": d["name"], "description": d["description"], "tiles": len(d["tiles"])} for d in dash.catalogue().values()]}


@router.get("/sam/analytics/dashboards/{did}")
async def dashboard(did: str, ctx: Ctx = Depends(require_bo("bo.analytics.view")), db: AsyncSession = Depends(get_db_read)):
    return await dash.run(db, ctx, did)


async def _company_ids(db: AsyncSession, ctx: Ctx) -> list[str]:
    scope = staff_scope(ctx)
    if scope is not None:
        return list(scope)
    return list((await db.scalars(select(Company.id))).all())


class SqlIn(BaseModel):
    sql: str
    reason: str | None = None


async def _guard(sql: str, reason: str | None) -> str:
    s = sbx.check(sql)
    if sbx.needs_reason(s) and len((reason or "").strip()) < 10:
        raise AppError("VALIDATION_ERROR", "This query reads accounts, payments or users. Say why you need it, in a sentence of at least 10 characters.")
    return s


async def _record(db: AsyncSession, ctx: Ctx, sql: str, reason: str | None, status: str, rows: int = 0, ms: int = 0, cols: list | None = None, export: bool = False, error: str | None = None) -> SandboxQuery:
    q = SandboxQuery(user_id=ctx.user_id, sql_text=sql[:8000], sql_hash=sbx.sql_hash(sql), row_count=rows, duration_ms=ms, columns_json=cols or [], views_json=sbx.views_used(sql), sensitive=sbx.needs_reason(sql),
                     reason=(reason or None), export=export, status=status, error=error)
    db.add(q)
    await audit(db, ctx, "analytics.sandbox_export" if export else "analytics.sandbox_query", "sandbox_query", None, after={"hash": q.sql_hash, "rows": rows, "views": q.views_json, "status": status}, reason=reason or "Sandbox query")
    return q


@router.get("/sam/sandbox/views")
async def views(ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db_read)):
    ids = await _company_ids(db, ctx)
    out = []
    for v in sbx.VIEWS:
        r = await sbx.execute(ids, f"SELECT * FROM {v} LIMIT 0", 1)
        out.append({"view": v, "columns": r["columns"], "sensitive": v in sbx.SENSITIVE_VIEWS, "about": sbx.DOC[v]})
    return {"items": out, "limits": {"screen_rows": sbx.SCREEN_ROWS, "export_rows": sbx.EXPORT_ROWS, "timeout_seconds": sbx.TIMEOUT_S}}


@router.post("/sam/sandbox/query")
async def query(body: SqlIn, ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db, scope="function")):
    sql = await _guard(body.sql, body.reason)
    try:
        r = await sbx.execute(await _company_ids(db, ctx), sql)
    except AppError as e:
        await _record(db, ctx, sql, body.reason, "timeout" if e.code == "TIMEOUT" else "denied" if e.code == "FORBIDDEN" else "error", error=e.message[:300])
        await db.commit()  # the refusal is kept even though the request fails
        raise
    await _record(db, ctx, sql, body.reason, "ok", len(r["rows"]), r["ms"], r["columns"])
    return {**r, "views": sbx.views_used(sql), "note": "Values are masked. For full values use Account Research."}


@router.post("/sam/sandbox/export")
async def export(body: SqlIn, ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db, scope="function")):
    sql = await _guard(body.sql, body.reason)
    if len((body.reason or "").strip()) < 10:
        raise AppError("VALIDATION_ERROR", "Say why you are exporting this, in a sentence of at least 10 characters.")
    r = await sbx.execute(await _company_ids(db, ctx), sql, sbx.EXPORT_ROWS)
    me = await db.get(User, ctx.user_id)
    await _record(db, ctx, sql, body.reason, "ok", len(r["rows"]), r["ms"], r["columns"], export=True)
    buf = io.StringIO()
    buf.write(sbx.watermark(me.login_id) + "\n")
    w = csv.writer(buf)
    w.writerow(r["columns"])
    w.writerows(r["rows"])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=sandbox_export.csv"})


@router.get("/sam/sandbox/history")
async def history(ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db_read)):
    rows = (await db.scalars(select(SandboxQuery).where(SandboxQuery.user_id == ctx.user_id).order_by(SandboxQuery.created_at.desc()).limit(50))).all()
    return {"items": [{"id": r.id, "sql": r.sql_text, "rows": r.row_count, "ms": r.duration_ms, "status": r.status, "export": r.export, "at": r.created_at.isoformat(), "views": r.views_json} for r in rows]}


class SaveIn(BaseModel):
    name: str
    sql: str
    team: str | None = None


@router.get("/sam/sandbox/saved")
async def saved(ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db_read)):
    me = await db.get(User, ctx.user_id)
    rows = (await db.scalars(select(SavedQuery).where(or_(SavedQuery.owner_id == ctx.user_id, SavedQuery.team == me.staff_role)).order_by(SavedQuery.name))).all()
    return {"items": [{"id": r.id, "name": r.name, "sql": r.sql_text, "team": r.team, "mine": r.owner_id == ctx.user_id, "promotion": r.promotion_status, "promoted_to": r.promoted_to} for r in rows]}


@router.post("/sam/sandbox/saved")
async def save(body: SaveIn, ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db, scope="function")):
    if not body.name.strip():
        raise AppError("VALIDATION_ERROR", "Give the query a name.")
    sql = sbx.check(body.sql)
    q = SavedQuery(name=body.name.strip(), sql_text=sql, owner_id=ctx.user_id, team=body.team or None)
    db.add(q)
    await db.flush()
    return {"id": q.id}


class PromoteIn(BaseModel):
    measure_name: str


@router.post("/sam/sandbox/saved/{qid}/promote")
async def promote(qid: str, body: PromoteIn, ctx: Ctx = Depends(require_bo("bo.analytics.sql")), db: AsyncSession = Depends(get_db, scope="function")):
    q = await db.get(SavedQuery, qid)
    if q is None or q.owner_id != ctx.user_id and q.team is None:
        raise AppError("NOT_FOUND", "That saved query does not exist.")
    if not body.measure_name.strip():
        raise AppError("VALIDATION_ERROR", "Name the measure you want.")
    q.promoted_to, q.promotion_status = body.measure_name.strip(), "requested"
    await audit(db, ctx, "analytics.promotion_requested", "saved_query", qid, after={"measure": q.promoted_to}, reason="Asked a report admin to review")
    return {"status": "requested"}


@router.post("/sam/sandbox/saved/{qid}/promotion-decision")
async def decide(qid: str, ctx: Ctx = Depends(require_bo("bo.analytics.promote")), db: AsyncSession = Depends(get_db, scope="function")):
    q = await db.get(SavedQuery, qid)
    if q is None or q.promotion_status != "requested":
        raise AppError("NOT_FOUND", "There is no promotion request for that query.")
    q.promotion_status = "done"
    await audit(db, ctx, "analytics.promotion_accepted", "saved_query", qid, after={"measure": q.promoted_to}, reason="Accepted for the semantic layer; a developer adds the measure to the YAML")
    return {"status": "done"}
