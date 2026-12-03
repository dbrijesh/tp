"""Special Reports API (SRP-04..10). Clients see only the reports of their own company, only for products they are enrolled in and have the permission for, and only for accounts they can see.
Bank staff see delivery status per product and the repair queue."""
from __future__ import annotations

import io
import re

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, require, require_bo
from app.core.errors import AppError
from app.entitlements import service as ents
from app.fileops import printimage, special
from app.models.identity import Company
from app.models.fileops import RejectRecord, SpecialReport, SpecialReportPage, SpecialReportRead

router = APIRouter(tags=["special-reports"])
MAX_ZIP = 100


async def _scope(db: AsyncSession, ctx: Ctx) -> tuple[set[str], set[str] | None]:
    """The product codes this user may open and the accounts they may see (None = all accounts)."""
    enrolled = await special.enrolled_products(db, ctx.company_id)
    prods = {c for c in enrolled if ctx.has(special.perm_code(c))}
    return prods, ents.allowed_accounts(ctx.ent, "reports.special.view")


def _visible(stmt, ctx: Ctx, prods: set[str], allowed: set[str] | None):  # noqa: ANN001, ANN202
    stmt = stmt.where(SpecialReport.company_id == ctx.company_id, SpecialReport.product_code.in_(prods or {"-"}))
    if allowed is not None:  # company-level reports (no account) stay visible; account reports only for accounts the user can see
        stmt = stmt.where(or_(SpecialReport.account_id.is_(None), SpecialReport.account_id.in_(allowed or {"-"})))
    return stmt


async def _one(db: AsyncSession, ctx: Ctx, rid: str) -> tuple[SpecialReport, set[str] | None]:
    prods, allowed = await _scope(db, ctx)
    r = await db.scalar(_visible(select(SpecialReport).where(SpecialReport.id == rid), ctx, prods, allowed))
    if r is None:
        raise AppError("NOT_FOUND", "Report not found.")
    return r, allowed


async def _pages(db: AsyncSession, r: SpecialReport, allowed: set[str] | None) -> list[SpecialReportPage]:
    stmt = select(SpecialReportPage).where(SpecialReportPage.report_id == r.id).order_by(SpecialReportPage.page_no)
    if allowed is not None:
        stmt = stmt.where(or_(SpecialReportPage.account_id.is_(None), SpecialReportPage.account_id.in_(allowed or {"-"})))
    return list((await db.scalars(stmt)).all())


@router.get("/special-reports/meta")
async def meta(ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    prods, allowed = await _scope(db, ctx)
    cat = special.products()
    return {"products": [{"code": c, "name": cat[c]["name"], "description": cat[c]["description"], "format": cat[c]["format"], "frequency": cat[c]["frequency"]} for c in sorted(prods, key=lambda x: cat[x]["name"])],
            "not_enrolled": [{"code": c, "name": p["name"]} for c, p in cat.items() if c not in prods][:50], "can_export": ctx.has("reports.special.export")}


@router.get("/special-reports")
async def list_reports(product: str | None = None, account_id: str | None = None, date_from: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"), date_to: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                       unread: bool | None = None, limit: int = Query(50, le=200), offset: int = 0, ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    prods, allowed = await _scope(db, ctx)
    stmt = _visible(select(SpecialReport), ctx, prods, allowed)
    if product:
        stmt = stmt.where(SpecialReport.product_code == product)
    if account_id:
        stmt = stmt.where(SpecialReport.account_id == account_id)
    if date_from:
        stmt = stmt.where(SpecialReport.report_date >= date_from)
    if date_to:
        stmt = stmt.where(SpecialReport.report_date <= date_to)
    read_ids = set((await db.scalars(select(SpecialReportRead.report_id).where(SpecialReportRead.user_id == ctx.user_id))).all())
    rows = (await db.scalars(stmt.order_by(SpecialReport.report_date.desc(), SpecialReport.created_at.desc()))).all()
    if unread is not None:
        rows = [r for r in rows if (r.id not in read_ids) == unread]
    total = len(rows)
    return {"items": [special.report_view(r, r.id not in read_ids) for r in rows[offset:offset + limit]], "total": total, "unread": sum(1 for r in rows if r.id not in read_ids)}


@router.get("/special-reports/search")
async def search_reports(q: str = Query(min_length=2, max_length=80), ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """SRP-05: finds the text in any report the user may open. Matches an account number, amount, trace number or any words."""
    prods, allowed = await _scope(db, ctx)
    hits = await special.search(db, ctx.company_id, q, allowed)
    ok = {r.id: r for r in (await db.scalars(_visible(select(SpecialReport).where(SpecialReport.id.in_([h["report_id"] for h in hits] or ["-"])), ctx, prods, allowed))).all()}
    return {"items": [{**h, "report": special.report_view(ok[h["report_id"]])} for h in hits if h["report_id"] in ok]}


class ZipIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=MAX_ZIP)


@router.post("/special-reports/zip")
async def zip_reports(body: ZipIn, ctx: Ctx = Depends(require("reports.special.export")), db: AsyncSession = Depends(get_db, scope="function")):
    items = []
    for rid in body.ids:
        r, allowed = await _one(db, ctx, rid)
        items.append((r, *(await _original(db, r, allowed))))
    await audit(db, ctx, "special_report.bulk_downloaded", "special_report", None, after={"count": len(items)}, company_id=ctx.company_id)
    return Response(special.bulk_zip([(r, b, e) for r, b, e in items]), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="special-reports.zip"'})


async def _original(db: AsyncSession, r: SpecialReport, allowed: set[str] | None) -> tuple[bytes, str]:
    if r.format == "print_image":
        return special.merged_text(await _pages(db, r, allowed)).encode(), ".txt"
    from pathlib import Path
    ext = {"csv": ".csv", "pdf": ".pdf", "x12": ".x12"}[r.format]
    return Path(r.file_path).read_bytes(), ext


@router.get("/special-reports/{rid}")
async def one(rid: str, ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r, allowed = await _one(db, ctx, rid)
    read = await db.scalar(select(SpecialReportRead.report_id).where(SpecialReportRead.report_id == rid, SpecialReportRead.user_id == ctx.user_id))
    pages = await _pages(db, r, allowed)
    return {**special.report_view(r, read is None), "visible_pages": len(pages), "hidden_pages": r.pages - len(pages)}


@router.post("/special-reports/{rid}/read")
async def mark_read(rid: str, ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r, _ = await _one(db, ctx, rid)
    if not await db.scalar(select(SpecialReportRead.report_id).where(SpecialReportRead.report_id == rid, SpecialReportRead.user_id == ctx.user_id)):
        db.add(SpecialReportRead(report_id=rid, user_id=ctx.user_id))
        await audit(db, ctx, "special_report.viewed", "special_report", rid, company_id=ctx.company_id)
    return {"read": True}


@router.get("/special-reports/{rid}/pages")
async def pages(rid: str, start: int = Query(1, ge=1), count: int = Query(5, ge=1, le=25), find: str | None = Query(None, max_length=80),
                ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Text of the pages the user may see, with page breaks kept. `find` lists the pages that contain a word (find in report)."""
    r, allowed = await _one(db, ctx, rid)
    if r.format != "print_image":
        raise AppError("VALIDATION_ERROR", "This report is not a text report. Use the table view or download it.")
    ps = await _pages(db, r, allowed)
    matches = [p.page_no for p in ps if find and find.lower() in p.text.lower()] if find else []
    sel = [p for p in ps if start <= p.page_no < start + count] if not find else [p for p in ps if p.page_no in matches[:count]]
    return {"total": len(ps), "matches": matches, "pages": [{"page": p.page_no, "text": p.text} for p in sel]}


@router.get("/special-reports/{rid}/table")
async def table(rid: str, ctx: Ctx = Depends(require("reports.special.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """SRP-09: a readable table for EDI 820 / 822 and a preview of CSV reports."""
    r, allowed = await _one(db, ctx, rid)
    if r.format not in ("x12", "csv"):
        raise AppError("VALIDATION_ERROR", "A table view is only available for EDI and CSV reports.")
    body, _ = await _original(db, r, allowed)
    raw = body.decode("utf-8", "replace")
    if r.format == "x12":
        return {"kind": "x12", "rows": printimage.x12_table(raw)[:2000]}
    import csv
    rows = list(csv.reader(io.StringIO(raw)))
    return {"kind": "csv", "header": rows[0] if rows else [], "rows": rows[1:201], "truncated": len(rows) > 201}


@router.get("/special-reports/{rid}/download")
async def download(rid: str, format: str = Query("original", pattern="^(original|pdf)$"), ctx: Ctx = Depends(require("reports.special.export")), db: AsyncSession = Depends(get_db, scope="function")):
    r, allowed = await _one(db, ctx, rid)
    if format == "pdf" and r.format == "print_image":
        body, mt, ext = printimage.to_pdf(r.title, [p.text for p in await _pages(db, r, allowed)]), "application/pdf", ".pdf"
    elif format == "pdf" and r.format != "pdf":
        raise AppError("VALIDATION_ERROR", "Only text reports can be converted to PDF. Download the original instead.")
    else:
        body, ext = await _original(db, r, allowed)
        mt = {".txt": "text/plain", ".csv": "text/csv", ".pdf": "application/pdf", ".x12": "text/plain"}[ext]
    await audit(db, ctx, "special_report.downloaded", "special_report", rid, after={"format": format}, company_id=ctx.company_id)
    return Response(body, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{special.download_name(r, ext)}"'})


# ---- bank staff (SRP-10) --------------------------------------------------------------------------------------------------------------------------
@router.get("/fileops/special-reports/status")
async def status(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await special.delivery_status(db)


@router.get("/fileops/special-reports/repair")
async def repair(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(RejectRecord).where(RejectRecord.interface_code.in_([f"FI-{n}" for n in range(131, 136)]), RejectRecord.status == "open").order_by(RejectRecord.created_at.desc()).limit(200))).all()
    return {"items": [{"id": r.id, "interface": r.interface_code, "page": r.record_no, "error": r.error, "field": r.field, "preview": re.sub(r"\s+", " ", r.raw or "")[:160]} for r in rows]}


@router.get("/fileops/special-reports/products")
async def catalogue(ctx: Ctx = Depends(require_bo("bo.fileops.view"))):
    return {"items": [{k: v for k, v in p.items()} for p in special.products().values()], "key_rules": special.key_rules()}


class EnrollIn(BaseModel):
    company_id: str
    products: list[str] = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=3, max_length=300)


@router.post("/fileops/special-reports/enrol")
async def enrol(body: EnrollIn, ctx: Ctx = Depends(require_bo("bo.clients.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """SRP-07: enrol a company in report products. Use '*' for all."""
    bad = [c for c in body.products if c != "*" and c not in special.products()]
    if bad:
        raise AppError("VALIDATION_ERROR", f"{bad[0]} is not a report product.")
    co = await db.get(Company, body.company_id)
    if co is None:
        raise AppError("NOT_FOUND", "Company not found.")
    if co.cos_code:  # SRP-07: the Class of Service says whether special reports are included, available on request, or not offered
        from app.sam import admin as sam_admin
        cv = await sam_admin.current_cos(db, co.cos_code)
        d = cv.definition_json if cv else {}
        if cv is not None and "SPECRPT" not in d.get("included", []) and "SPECRPT" not in d.get("available", []):
            raise AppError("VALIDATION_ERROR", f"The {co.cos_code} Class of Service does not offer special reports. Change the Class of Service first.")
    row = await special.enroll(db, body.company_id, body.products)
    await audit(db, ctx, "special_report.enrolled", "company", body.company_id, after={"products": row.features_json, "reason": body.reason}, company_id=body.company_id)
    return {"products": row.features_json}


_ = func
