"""Reports, builder, schedules, statements and documents (RPT-01..08)."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.filestore import store
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.reports import builder, library
from app.models.accounts import Account, Statement, Transaction
from app.models.platform import Document, ReportDefinition, ReportRun, ReportSchedule

router = APIRouter(tags=["reports"])
D = Decimal


@router.get("/reports/library")
async def lib(ctx: Ctx = Depends(require("reports.view"))):
    return {"items": [{"key": r["key"], "label": r["label"], "description": r["description"], "variants": ["summary", "detailed"], "allowed": ctx.has(r["perm"])} for r in library.LIBRARY.values()]}


class RunIn(BaseModel):
    key: str
    variant: str = "summary"
    params: dict = {}
    save: bool = True


@router.post("/reports/run")
async def run(body: RunIn, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    res = await library.run_report(db, ctx, body.key, body.variant, body.params)
    out = {"result": res}
    if body.save:
        r = ReportRun(id=uuid7(), company_id=ctx.company_id, report_key=body.key, variant=body.variant, status="done", params_json=body.params, result_json=res, generated_by=ctx.user_id, created_by=ctx.user_id)
        db.add(r)
        out["run_id"] = r.id
    return out


# ------------------------------------------------------------ builder (RPT-04)
@router.get("/reports/builder/sources")
async def sources(ctx: Ctx = Depends(require("reports.build"))):
    return {"sources": {k: {"label": v["label"], "columns": [{"key": c, "label": l, "kind": kd} for c, (l, kd, _f) in v["columns"].items()], "group_by": v["group_by"]} for k, v in builder.SOURCES.items() if ctx.has(v["perm"])}}


class BuildIn(BaseModel):
    source: str
    columns: list[str] = Field(min_length=1)
    filters: dict = {}
    group_by: str | None = None
    sort: str | None = None
    sort_dir: str = Field(default="asc", pattern="^(asc|desc)$")
    totals: bool = True
    limit: int = Field(default=2000, le=20000)


@router.post("/reports/builder/run")
async def build_run(body: BuildIn, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    res = await builder.run(db, ctx, body.model_dump())
    res["header"] = {"report": f"Custom: {body.source}", "variant": "custom", "generated_at": clock.now().isoformat(timespec="seconds"), "filters": body.filters, "data_as_of": clock.today().isoformat(), "user": ctx.user.display_name,
                     "company": ctx.company.name if ctx.company else None}
    return res


class DefIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    report_key: str
    variant: str = "summary"
    config: dict = {}
    shared: bool = False


@router.get("/reports/definitions")
async def defs(ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ReportDefinition).where(ReportDefinition.company_id == ctx.company_id, or_(ReportDefinition.owner_user_id == ctx.user_id, ReportDefinition.shared.is_(True))).order_by(ReportDefinition.name))).all()
    return {"items": [to_dict(r) | {"mine": r.owner_user_id == ctx.user_id} for r in rows]}


@router.post("/reports/definitions")
async def save_def(body: DefIn, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.report_key != "custom" and body.report_key not in library.LIBRARY:
        raise AppError("VALIDATION_ERROR", "Unknown report.")
    if await db.scalar(select(ReportDefinition.id).where(ReportDefinition.company_id == ctx.company_id, ReportDefinition.owner_user_id == ctx.user_id, func.lower(ReportDefinition.name) == body.name.lower())):
        raise AppError("CONFLICT", "You already have a saved report with that name.")
    r = ReportDefinition(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, name=body.name, report_key=body.report_key, variant=body.variant, config_json=body.config, shared=body.shared, created_by=ctx.user_id)
    db.add(r)
    return to_dict(r)


@router.post("/reports/definitions/{rid}/share")
async def share_def(rid: str, shared: bool = True, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ReportDefinition, rid)
    if r.owner_user_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Only the owner can change sharing.")
    r.shared = shared
    return to_dict(r)


@router.delete("/reports/definitions/{rid}")
async def del_def(rid: str, ctx: Ctx = Depends(require("reports.build")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ReportDefinition, rid)
    if r.owner_user_id != ctx.user_id:
        raise AppError("FORBIDDEN", "Only the owner can delete a saved report.")
    for sc in (await db.scalars(select(ReportSchedule).where(ReportSchedule.definition_id == r.id))).all():
        await db.delete(sc)
    await db.delete(r)
    return {"ok": True}


@router.post("/reports/definitions/{rid}/run")
async def run_def(rid: str, ctx: Ctx = Depends(require("reports.run")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ReportDefinition, rid)
    return {"result": await execute_definition(db, ctx, r)}


async def execute_definition(db: AsyncSession, ctx: Ctx, r: ReportDefinition) -> dict:
    if r.report_key == "custom":
        res = await builder.run(db, ctx, r.config_json)
        res["header"] = {"report": r.name, "variant": "custom", "generated_at": clock.now().isoformat(timespec="seconds"), "filters": r.config_json.get("filters", {}), "data_as_of": clock.today().isoformat(), "user": ctx.user.display_name,
                         "company": ctx.company.name if ctx.company else None}
        return res
    return await library.run_report(db, ctx, r.report_key, r.variant, r.config_json)


# ------------------------------------------------------------ run inbox & schedules (RPT-05)
@router.get("/reports/runs")
async def runs(unread: bool = False, limit: int = Query(50, le=200), ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ReportRun).where(ReportRun.company_id == ctx.company_id, ReportRun.generated_by == ctx.user_id)
    if unread:
        stmt = stmt.where(ReportRun.read_at.is_(None))
    rows = (await db.scalars(stmt.order_by(ReportRun.created_at.desc()).limit(limit))).all()
    return {"items": [to_dict(r, exclude={"result_json"}) | {"read": r.read_at is not None, "rows": len((r.result_json or {}).get("rows", []))} for r in rows]}


@router.get("/reports/runs/{rid}")
async def get_run(rid: str, ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    r = await get_scoped(db, ctx, ReportRun, rid)
    if r.generated_by != ctx.user_id:
        raise AppError("NOT_FOUND", "Report run not found.")
    r.read_at = r.read_at or utcnow()
    return to_dict(r)


class SchedIn(BaseModel):
    definition_id: str
    frequency: str = Field(pattern="^(daily|weekly|monthly)$")
    time_of_day: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    day: int | None = Field(default=None, ge=1, le=31)
    delivery: dict = {"portal": True}
    format: str = Field(default="pdf", pattern="^(pdf|csv|xlsx)$")


def _next_run(freq: str, tod: str, day: int | None, after: datetime) -> datetime:
    h, m = (int(x) for x in tod.split(":"))
    local = after.astimezone(clock.tz)
    cand = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if freq == "daily":
        if cand <= local:
            cand += timedelta(days=1)
    elif freq == "weekly":
        target = (day or 1) - 1  # 1 = Monday
        cand += timedelta(days=(target - cand.weekday()) % 7)
        if cand <= local:
            cand += timedelta(days=7)
    else:
        d = min(day or 1, 28)
        cand = cand.replace(day=d)
        if cand <= local:
            cand = (cand.replace(day=1) + timedelta(days=32)).replace(day=d)
    return cand.astimezone(utcnow().tzinfo)


@router.get("/reports/schedules")
async def schedules(ctx: Ctx = Depends(require("reports.schedule")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.execute(select(ReportSchedule, ReportDefinition.name).join(ReportDefinition, ReportDefinition.id == ReportSchedule.definition_id).where(ReportSchedule.company_id == ctx.company_id))).all()
    return {"items": [to_dict(s) | {"report": n} for s, n in rows]}


@router.post("/reports/schedules")
async def add_schedule(body: SchedIn, ctx: Ctx = Depends(require("reports.schedule")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await get_scoped(db, ctx, ReportDefinition, body.definition_id)
    if not (body.delivery.get("portal") or body.delivery.get("email") or body.delivery.get("file_exchange")):
        raise AppError("VALIDATION_ERROR", "Choose at least one delivery: portal inbox, email link or file exchange.")
    if body.frequency in ("weekly", "monthly") and body.day is None:
        raise AppError("VALIDATION_ERROR", "Choose a day for weekly (1=Mon..7=Sun) or monthly (1-28) schedules.")
    sc = ReportSchedule(id=uuid7(), company_id=ctx.company_id, definition_id=d.id, owner_user_id=ctx.user_id, frequency=body.frequency, time_of_day=body.time_of_day, day=body.day, delivery_json=body.delivery, format=body.format,
                        next_run_at=_next_run(body.frequency, body.time_of_day, body.day, utcnow()), active=True, created_by=ctx.user_id)
    db.add(sc)
    await audit(db, ctx, "report.scheduled", "report_schedule", sc.id, after=body.model_dump())
    return to_dict(sc)


@router.delete("/reports/schedules/{sid}")
async def del_schedule(sid: str, ctx: Ctx = Depends(require("reports.schedule")), db: AsyncSession = Depends(get_db, scope="function")):
    sc = await get_scoped(db, ctx, ReportSchedule, sid)
    await db.delete(sc)
    return {"ok": True}


async def render_file(res: dict, fmt: str) -> tuple[bytes, str, str]:
    cols, rows = res["columns"], res["rows"]
    if fmt == "csv":
        out = io.StringIO()
        import csv

        w = csv.writer(out)
        w.writerow([c["label"] for c in cols])
        for r in rows:
            w.writerow([r.get(c["key"], "") for c in cols])
        return out.getvalue().encode("utf-8-sig"), "csv", "text/csv"
    if fmt == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append([c["label"] for c in cols])
        for r in rows:
            ws.append([float(r[c["key"]]) if c["kind"] == "money" and r.get(c["key"]) not in ("", None) else r.get(c["key"], "") for c in cols])
        b = io.BytesIO()
        wb.save(b)
        return b.getvalue(), "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    from app.formats.pdf import Doc

    h = res.get("header", {})
    doc = Doc(h.get("report", "Report"), landscape=len(cols) > 7, subtitle=f"Generated {h.get('generated_at', '')}  |  as of {h.get('data_as_of', '')}  |  {h.get('user', '')}  |  filters: {h.get('filters') or 'none'}")
    doc.table([c["label"] for c in cols], [[r.get(c["key"], "") for c in cols] for r in rows[:5000]], aligns=["R" if c["kind"] in ("money", "int") else "L" for c in cols], size=7)
    return doc.output_bytes(), "pdf", "application/pdf"


async def run_due_schedules(s: AsyncSession) -> int:
    """Worker job: run due schedules, deliver to portal inbox, email (secure link) and/or file exchange."""
    from app.core.deps import build_ctx
    from app.domain.alerts import service as alerts
    from app.models.platform import FileExchangeItem

    n = 0
    due = (await s.scalars(select(ReportSchedule).where(ReportSchedule.active.is_(True), ReportSchedule.next_run_at <= utcnow()))).all()
    for sc in due:
        d = await s.get(ReportDefinition, sc.definition_id)
        sc.next_run_at = _next_run(sc.frequency, sc.time_of_day, sc.day, utcnow())
        if d is None:
            continue
        try:
            async with s.begin_nested():
                ctx = await build_ctx(s, sc.owner_user_id, sc.company_id)
                res = await execute_definition(s, ctx, d)
                data, ext, _ct = await render_file(res, sc.format)
                key = f"reports/{sc.company_id}/{uuid7()}.{ext}"
                store.put(key, data)
                run_ = ReportRun(id=uuid7(), company_id=sc.company_id, definition_id=d.id, report_key=d.report_key, variant=d.variant, status="done", params_json=d.config_json, result_json=res, file_key=key, generated_by=sc.owner_user_id,
                                 schedule_id=sc.id)
                s.add(run_)
                dl = sc.delivery_json or {}
                if dl.get("email"):
                    await alerts.emit(s, "report.ready", sc.company_id, user_id=sc.owner_user_id, title=f"Scheduled report ready: {d.name}", body="Open the secure link to view it. Reports are never sent as attachments.",
                                      link=f"/reports/runs/{run_.id}", force_channels=["in_app", "email"])
                elif dl.get("portal"):
                    await alerts.emit(s, "report.ready", sc.company_id, user_id=sc.owner_user_id, title=f"Scheduled report ready: {d.name}", link=f"/reports/runs/{run_.id}")
                if dl.get("file_exchange"):
                    s.add(FileExchangeItem(id=uuid7(), company_id=sc.company_id, direction="out", kind="report", format=ext, filename=f"{d.name.replace(' ', '_')}_{clock.today()}.{ext}", file_key=key, status="processed",
                                           size_bytes=len(data), rows_total=len(res["rows"]), rows_ok=len(res["rows"])))
                n += 1
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger("etreasury.reports").exception("scheduled report %s failed", sc.id)
    return n


@router.get("/reports/runs/{rid}/download")
async def download_run(rid: str, format: str = Query("pdf", pattern="^(pdf|csv|xlsx)$"), ctx: Ctx = Depends(require("reports.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    r = await get_scoped(db, ctx, ReportRun, rid)
    if r.generated_by != ctx.user_id or not r.result_json:
        raise AppError("NOT_FOUND", "Report run not found.")
    data, ext, ct = await render_file(r.result_json, format)
    r.read_at = r.read_at or utcnow()
    return Response(data, media_type=ct, headers={"Content-Disposition": f'attachment; filename="{r.report_key}.{ext}"'})


# ------------------------------------------------------------ statements (RPT-01)
def _stmt_pdf(st: Statement, acct: Account, rows: list[Transaction]) -> bytes:
    from app.formats.pdf import Doc

    kind = "Account analysis statement" if st.kind == "analysis" else "Account statement"
    doc = Doc(f"{kind}: {acct.nickname or acct.account_number_last4}", subtitle=f"{st.period_start} to {st.period_end}  |  account ending {acct.account_number_last4}  |  {acct.currency}")
    doc.table(["Item", "Amount"], [["Opening balance", format(st.opening_balance, ",.2f")], ["Closing balance", format(st.closing_balance, ",.2f")]], aligns=["L", "R"], size=9)
    doc.table(["Date", "Description", "Debit", "Credit"], [[t.posted_date, t.description, format(t.amount, ",.2f") if t.dc == "D" else "", format(t.amount, ",.2f") if t.dc == "C" else ""] for t in rows], aligns=["L", "L", "R", "R"], size=7)
    return doc.output_bytes()


async def _statement_bytes(db: AsyncSession, st: Statement) -> bytes:
    if st.file_key and store.exists(st.file_key):
        return store.get(st.file_key)
    acct = await db.get(Account, st.account_id)
    stmt = select(Transaction).where(Transaction.account_id == st.account_id, Transaction.posted_date >= st.period_start, Transaction.posted_date <= st.period_end, Transaction.status == "posted")
    if st.kind == "analysis":
        stmt = stmt.where(Transaction.rail == "fee")
    rows = (await db.scalars(stmt.order_by(Transaction.posted_date).limit(1500))).all()
    data = _stmt_pdf(st, acct, list(rows))
    key = f"statements/{st.company_id}/{st.id}.pdf"
    store.put(key, data)
    st.file_key = key
    return data


@router.get("/statements")
async def statements(account_id: str | None = None, kind: str | None = None, year: int | None = None, limit: int = Query(100, le=500), offset: int = 0, ctx: Ctx = Depends(require("statements.view")),
                     db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Statement, Account.nickname, Account.account_number_last4).join(Account, Account.id == Statement.account_id).where(Statement.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(Statement.account_id == account_id)
    if kind:
        stmt = stmt.where(Statement.kind == kind)
    if year:
        stmt = stmt.where(Statement.period_end >= f"{year}-01-01", Statement.period_end <= f"{year}-12-31")
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.execute(stmt.order_by(Statement.period_end.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "archive_years": 7, "items": [to_dict(s, exclude={"file_key"}) | {"account": n or f"••••{l4}"} for s, n, l4 in rows]}


@router.get("/statements/{sid}/pdf")
async def statement_pdf(sid: str, ctx: Ctx = Depends(require("statements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    st = await get_scoped(db, ctx, Statement, sid)
    data = await _statement_bytes(db, st)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="statement_{st.period_end}.pdf"'})


class ZipIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=120)


@router.post("/statements/zip")
async def statements_zip(body: ZipIn, ctx: Ctx = Depends(require("statements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Bulk download as a ZIP."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for sid in body.ids:
            st = await get_scoped(db, ctx, Statement, sid)
            a = await db.get(Account, st.account_id)
            z.writestr(f"{a.account_number_last4}_{st.kind}_{st.period_end}.pdf", await _statement_bytes(db, st))
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="statements.zip"'})


class AnalysisIn(BaseModel):
    account_id: str
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


@router.post("/statements/analysis")
async def make_analysis(body: AnalysisIn, ctx: Ctx = Depends(require("statements.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Analysis (fee) statement for a month, generated on request."""
    a = await get_scoped(db, ctx, Account, body.account_id)
    y, m = int(body.month[:4]), int(body.month[5:])
    start = f"{body.month}-01"
    end = ((datetime(y, m, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)).strftime("%Y-%m-%d")
    ex = await db.scalar(select(Statement).where(Statement.account_id == a.id, Statement.kind == "analysis", Statement.period_end == end))
    if ex:
        return to_dict(ex, exclude={"file_key"})
    st = Statement(id=uuid7(), company_id=a.company_id, account_id=a.id, period_start=start, period_end=end, kind="analysis", opening_balance=D(0), closing_balance=D(0))
    db.add(st)
    await db.flush()
    await _statement_bytes(db, st)
    return to_dict(st, exclude={"file_key"})


# ------------------------------------------------------------ documents (RPT-02)
@router.get("/documents")
async def documents(kind: str | None = None, q: str | None = None, unread: bool = False, account_id: str | None = None, limit: int = Query(100, le=500), offset: int = 0,
                    ctx: Ctx = Depends(require("documents.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Document).where(Document.company_id.in_(ctx.company_ids))
    if kind:
        stmt = stmt.where(Document.kind == kind)
    if q:
        stmt = stmt.where(or_(Document.title.ilike(f"%{q}%"), Document.body_text.ilike(f"%{q}%")))
    if unread:
        stmt = stmt.where(Document.read_at.is_(None))
    if account_id:
        stmt = stmt.where(Document.account_id == account_id)
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(Document.document_date.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "items": [to_dict(d, exclude={"body_text", "file_key"}) | {"read": d.read_at is not None} for d in rows]}


@router.get("/documents/{did}")
async def get_doc(did: str, ctx: Ctx = Depends(require("documents.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    d = await get_scoped(db, ctx, Document, did)
    d.read_at = d.read_at or utcnow()
    return to_dict(d, exclude={"file_key"})


@router.get("/documents/{did}/pdf")
async def doc_pdf(did: str, ctx: Ctx = Depends(require("documents.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    from app.formats.pdf import Doc

    d = await get_scoped(db, ctx, Document, did)
    d.read_at = d.read_at or utcnow()
    if d.file_key and store.exists(d.file_key):
        data = store.get(d.file_key)
    else:
        doc = Doc(d.title, subtitle=d.document_date)
        doc.para(d.body_text or "")
        data = doc.output_bytes()
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{d.kind}_{d.document_date}.pdf"'})


@router.post("/documents/{did}/read")
async def mark_doc(did: str, read: bool = True, ctx: Ctx = Depends(require("documents.view")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await get_scoped(db, ctx, Document, did)
    d.read_at = utcnow() if read else None
    return {"read": read}


_ = Transaction
