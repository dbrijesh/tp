"""Host-to-host file exchange (INT-01), ERP connectors (INT-04) and the accounting reconciliation feed (INT-05)."""
from __future__ import annotations

import io
import re
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.filestore import store
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.exports import service as exp
from app.formats import iso20022 as X
from app.models.accounts import Account
from app.models.payments import FileImport, Payment
from app.models.platform import ConnectedApp, FileExchangeItem

router = APIRouter(tags=["integrations"])
OUT_KINDS = {"bai2": ("bai2", "bai"), "mt940": ("mt940", "sta"), "mt942": ("mt942", "sta"), "camt052": ("camt052", "xml"), "camt053": ("camt053", "xml"), "camt054": ("camt054", "xml"), "pain002": ("pain002", "xml")}
IN_KINDS = ["payments", "positive_pay"]
ERP = {"sap": {"label": "SAP", "format": "camt053", "inbound": "pain.001", "notes": "Payment files as pain.001; bank statements as camt.053 for FF_5 / bank statement import."},
       "oracle": {"label": "Oracle Fusion", "format": "bai2", "inbound": "nacha", "notes": "BAI2 prior-day file for Cash Management bank statement import."},
       "netsuite": {"label": "NetSuite", "format": "csv", "inbound": "csv", "notes": "CSV transaction export mapped to the NetSuite bank import columns."},
       "quickbooks": {"label": "QuickBooks", "format": "qbo", "inbound": "csv", "notes": "QBO (Web Connect) file you import under Banking > Upload."},
       "xero": {"label": "Xero", "format": "csv", "inbound": "csv", "notes": "CSV statement file in Xero's bank statement import layout (Date, Amount, Payee, Description, Reference)."}}


def _view(f: FileExchangeItem) -> dict:
    return to_dict(f, exclude={"file_key"}) | {"has_file": bool(f.file_key)}


@router.get("/files")
async def list_files(direction: str | None = None, kind: str | None = None, status: str | None = None, date_from: str | None = None, date_to: str | None = None, limit: int = Query(100, le=500), offset: int = 0,
                     ctx: Ctx = Depends(require("files.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FileExchangeItem).where(FileExchangeItem.company_id.in_(ctx.company_ids))
    if direction:
        stmt = stmt.where(FileExchangeItem.direction == direction)
    if kind:
        stmt = stmt.where(FileExchangeItem.kind == kind)
    if status:
        stmt = stmt.where(FileExchangeItem.status == status)
    if date_from:
        stmt = stmt.where(func.date(FileExchangeItem.created_at) >= date_from)
    if date_to:
        stmt = stmt.where(func.date(FileExchangeItem.created_at) <= date_to)
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(FileExchangeItem.created_at.desc()).limit(limit).offset(offset))).all()
    return {"total": total, "items": [_view(r) for r in rows], "statuses": ["received", "validated", "processing", "processed", "partially_rejected", "rejected"]}


@router.get("/files/{fid}")
async def get_file(fid: str, ctx: Ctx = Depends(require("files.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return _view(await get_scoped(db, ctx, FileExchangeItem, fid))


@router.get("/files/{fid}/download")
async def download_file(fid: str, ctx: Ctx = Depends(require("files.download")), db: AsyncSession = Depends(get_db, scope="function")):
    f = await get_scoped(db, ctx, FileExchangeItem, fid)
    if not f.file_key or not store.exists(f.file_key):
        raise AppError("NOT_FOUND", "This demo file has no content to download.")
    await audit(db, ctx, "files.downloaded", "file_exchange_item", f.id, after={"filename": f.filename})
    return Response(store.get(f.file_key), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{f.filename}"'})


@router.post("/files/upload")
async def upload(file: UploadFile = File(...), kind: str = Form("payments"), debit_account_id: str | None = Form(None), account_id: str | None = Form(None),
                 ctx: Ctx = Depends(require("files.upload")), db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated SFTP drop: payments (NACHA, pain.001, CSV) are validated into an import for confirmation; positive pay issue files create issues."""
    if kind not in IN_KINDS:
        raise AppError("VALIDATION_ERROR", f"Upload kind must be one of {', '.join(IN_KINDS)}.")
    raw = await file.read()
    if not raw:
        raise AppError("FILE_INVALID", "The file is empty.")
    if len(raw) > 60_000_000:
        raise AppError("FILE_INVALID", "The file is larger than 60 MB.")
    text = raw.decode("utf-8-sig", errors="replace")
    name = re.sub(r"[^A-Za-z0-9._\-]", "_", file.filename or "upload")[:120]
    key = store.put(f"exchange/{ctx.company_id}/in/{uuid7()}-{name}", raw)
    item = FileExchangeItem(id=uuid7(), company_id=ctx.company_id, direction="in", kind=kind, format="", filename=name, file_key=key, status="received", size_bytes=len(raw), created_by=ctx.user_id)
    db.add(item)
    await db.flush()
    item.status = "processing"
    errors: list[dict] = []
    if kind == "payments":
        from app.domain.payments import imports

        ctx.need("payments.import")
        fmt = imports.detect_format(name, text[:600])
        item.format = fmt
        rows, ferrs = [], []
        if fmt == "nacha":
            rows, ferrs = imports.parse_nacha_rows(text)
        elif fmt == "pain001":
            rows, ferrs = imports.parse_pain001_rows(raw)
        elif fmt == "csv":
            rows, _meta = imports.parse_csv(text, None)
        else:
            raise AppError("FILE_INVALID", "Unrecognised payment file. Use NACHA, pain.001 or CSV.")
        if fmt == "nacha" and not debit_account_id:
            raise AppError("VALIDATION_ERROR", "Choose the debit account for a NACHA file.")
        await imports.validate_rows(db, ctx, rows, debit_account_id)
        sm = imports.summarize(rows)
        errors = ferrs + [{"row": r["row"], "message": e if isinstance(e, str) else e.get("message", str(e)), "field": (e.get("field") if isinstance(e, dict) else None)} for r in rows for e in (r.get("errors") or [])]
        item.rows_total, item.rows_ok = sm["rows_total"], sm["rows_ok"]
        item.status = "rejected" if not sm["rows_ok"] else "partially_rejected" if sm["rows_error"] or ferrs else "validated"
        imp = FileImport(id=uuid7(), company_id=ctx.company_id, kind="payments", format=fmt, filename=name, file_key=key, status="validated" if sm["rows_ok"] else "rejected", debit_account_id=debit_account_id,
                         rows_total=sm["rows_total"], rows_ok=sm["rows_ok"], rows_error=sm["rows_error"], rows_json=rows, errors_json=ferrs, progress=100, created_by=ctx.user_id)
        db.add(imp)
        item.account_id = debit_account_id
    else:
        from app.domain.pospay.router import CSV_FIELDS
        from decimal import Decimal, InvalidOperation
        from datetime import date as _date
        import csv

        ctx.need("pospay.issue")
        item.format = "csv"
        from app.models.ops import CheckIssue

        accts = {a.account_number_last4: a for a in (await db.scalars(select(Account).where(Account.company_id.in_(ctx.company_ids)))).all()}
        fixed = await db.get(Account, account_id) if account_id else None
        ok = total = 0
        for i, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
            total += 1
            n = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            row = {f: next((n[x] for x in names if x in n), None) for f, names in CSV_FIELDS.items()}
            try:
                a = fixed or accts.get((row.get("account") or "")[-4:])
                if a is None:
                    raise ValueError("Account not found.")
                ctx.need("pospay.issue", a.id)
                if not (row.get("check_number") or "").isdigit():
                    raise ValueError("Check number must be digits.")
                amt = Decimal((row.get("amount") or "x").replace(",", ""))
                dte = _date.fromisoformat(row["issue_date"]).isoformat()
                if await db.scalar(select(CheckIssue.id).where(CheckIssue.account_id == a.id, CheckIssue.check_number == row["check_number"])):
                    raise ValueError("Check already on the register.")
                db.add(CheckIssue(id=uuid7(), company_id=a.company_id, account_id=a.id, check_number=row["check_number"], amount=amt, issue_date=dte, payee_name=row.get("payee_name"), source="file", created_by=ctx.user_id))
                ok += 1
            except (ValueError, KeyError, TypeError, InvalidOperation, AppError) as e:
                errors.append({"row": i, "message": "Amount is not a number." if isinstance(e, InvalidOperation) else str(getattr(e, "message", e))})
        item.rows_total, item.rows_ok = total, ok
        item.status = "rejected" if not ok else "partially_rejected" if errors else "processed"
    item.errors_json = errors[:200]
    await audit(db, ctx, "files.uploaded", "file_exchange_item", item.id, after={"filename": name, "kind": kind, "status": item.status})
    return _view(item)


class GenIn(BaseModel):
    kind: str
    date_from: str | None = None
    date_to: str | None = None
    account_ids: list[str] = []


async def generate_outbound(db: AsyncSession, ctx: Ctx, kind: str, d_from: str, d_to: str, account_ids: list[str] | None = None, source: str = "manual") -> FileExchangeItem:
    """Build a statement/reporting file for the company and place it in the outbox (INT-01, INT-05)."""
    if kind not in OUT_KINDS:
        raise AppError("VALIDATION_ERROR", f"Unknown file kind {kind}.")
    if kind == "pain002":
        pays = (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.value_date >= d_from, Payment.value_date <= d_to, Payment.status.in_(("COMPLETED", "REJECTED_BY_BANK", "FORMAT_REJECTED", "ACKNOWLEDGED"))).limit(2000))).all()
        items = [{"end_to_end_id": (p.e2e_id or p.reference)[:35], "status": "ACCP" if p.status in ("COMPLETED", "ACKNOWLEDGED") else "RJCT", "reason_code": p.reject_code if p.status not in ("COMPLETED", "ACKNOWLEDGED") else None} for p in pays]
        data = X.build_pain002(f"PS{clock.now():%Y%m%d%H%M%S}", f"BATCH-{d_to}", "ACCP" if all(i["status"] == "ACCP" for i in items) else "PART", [{"pmt_inf_id": "PMT1", "status": "ACCP", "txs": items}] if items else [])
        n = len(items)
        ext = "xml"
    else:
        f: dict = {"date": {"from": d_from, "to": d_to}, "statuses": ["posted"]}
        if account_ids:
            f["account_ids"] = account_ids
        ds = await exp.txn_source(db, ctx, f, {"columns": ["posted_date", "value_date", "account", "dc", "amount", "currency", "bai_type_code", "description", "counterparty_name", "bank_ref", "customer_ref", "remittance_text", "end_to_end_id", "uetr", "status"]})
        _e, _c, writer = exp.WRITERS[OUT_KINDS[kind][0]]
        tmp = Path(settings.data_dir / "files" / "tmp")
        tmp.mkdir(parents=True, exist_ok=True)
        path = tmp / f"{uuid7()}.out"

        async def noprog(_p: int) -> None:
            return None
        n = await writer(path, ds, {"include_addenda": True}, noprog)
        data = path.read_bytes()
        path.unlink(missing_ok=True)
        ext = OUT_KINDS[kind][1]
    name = f"{kind}_{ctx.company.short_code if ctx.company else 'co'}_{d_to.replace('-', '')}.{ext}"
    key = store.put(f"exchange/{ctx.company_id}/out/{uuid7()}-{name}", data)
    item = FileExchangeItem(id=uuid7(), company_id=ctx.company_id, direction="out", kind=kind, format=OUT_KINDS[kind][0], filename=name, file_key=key, status="processed", size_bytes=len(data), rows_total=n, rows_ok=n, created_by=ctx.user_id)
    db.add(item)
    await audit(db, ctx, "files.generated", "file_exchange_item", item.id, after={"kind": kind, "from": d_from, "to": d_to, "source": source})
    return item


@router.post("/files/generate")
async def generate(body: GenIn, ctx: Ctx = Depends(require("files.download")), db: AsyncSession = Depends(get_db, scope="function")):
    to = body.date_to or clock.today().isoformat()
    fr = body.date_from or (clock.today() - timedelta(days=1)).isoformat()
    if fr > to:
        raise AppError("VALIDATION_ERROR", "The start date must be on or before the end date.")
    return _view(await generate_outbound(db, ctx, body.kind, fr, to, body.account_ids))


async def daily_feed(s: AsyncSession) -> int:
    """INT-05: a daily camt.053 per company is delivered to file exchange (and is therefore also available through the API)."""
    from app.core.deps import build_ctx
    from app.models.identity import Company, User

    n = 0
    today = clock.today().isoformat()
    for co in (await s.scalars(select(Company).where(Company.parent_company_id.is_(None), Company.status == "active"))).all():
        if await s.scalar(select(FileExchangeItem.id).where(FileExchangeItem.company_id == co.id, FileExchangeItem.kind == "camt053", FileExchangeItem.filename.like(f"%{today.replace('-', '')}%"), FileExchangeItem.direction == "out")):
            continue
        u = await s.scalar(select(User).where(User.company_id == co.id, User.status == "active").limit(1))
        if u is None:
            continue
        ctx = await build_ctx(s, u.id, co.id)
        try:
            async with s.begin_nested():
                await generate_outbound(s, ctx, "camt053", today, today, None, "daily feed")
            n += 1
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger("etreasury.files").exception("daily feed failed for %s", co.short_code)
    return n


# ------------------------------------------------------------ ERP connectors (INT-04)
@router.get("/connected-apps")
async def apps(ctx: Ctx = Depends(require("files.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = {a.app: a for a in (await db.scalars(select(ConnectedApp).where(ConnectedApp.company_id == ctx.company_id))).all()}
    return {"items": [{"app": k, "label": v["label"], "export_format": v["format"], "inbound_format": v["inbound"], "notes": v["notes"], "status": rows[k].status if k in rows else "disconnected",
                       "last_sync_at": rows[k].last_sync_at.isoformat() if k in rows and rows[k].last_sync_at else None} for k, v in ERP.items()]}


async def _app(db: AsyncSession, ctx: Ctx, name: str) -> ConnectedApp:
    if name not in ERP:
        raise AppError("NOT_FOUND", "Unknown connector.")
    a = await db.scalar(select(ConnectedApp).where(ConnectedApp.company_id == ctx.company_id, ConnectedApp.app == name))
    if a is None:
        a = ConnectedApp(id=uuid7(), company_id=ctx.company_id, app=name, status="disconnected", config_json={"format": ERP[name]["format"]})
        db.add(a)
    return a


@router.post("/connected-apps/{name}/connect")
async def connect(name: str, ctx: Ctx = Depends(require("files.upload")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await _app(db, ctx, name)
    a.status = "connected"
    await audit(db, ctx, "integration.connected", "connected_app", a.id, after={"app": name})
    return {"app": name, "status": a.status}


@router.post("/connected-apps/{name}/disconnect")
async def disconnect(name: str, ctx: Ctx = Depends(require("files.upload")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await _app(db, ctx, name)
    a.status = "disconnected"
    await audit(db, ctx, "integration.disconnected", "connected_app", a.id, after={"app": name})
    return {"app": name, "status": a.status}


@router.post("/connected-apps/{name}/sync")
async def sync(name: str, ctx: Ctx = Depends(require("files.download")), db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated sync: build yesterday's statement in the connector's format and drop it in the outbox."""
    a = await _app(db, ctx, name)
    if a.status != "connected":
        raise AppError("INVALID_TRANSITION", f"{ERP[name]['label']} is not connected. Connect it first.")
    fmt = ERP[name]["format"]
    today = clock.today()
    if fmt in OUT_KINDS:
        item = await generate_outbound(db, ctx, fmt, (today - timedelta(days=1)).isoformat(), today.isoformat(), None, f"{name} sync")
    else:
        ds = await exp.txn_source(db, ctx, {"date": {"from": (today - timedelta(days=1)).isoformat(), "to": today.isoformat()}, "statuses": ["posted"]}, {})
        e, _c, writer = exp.WRITERS["csv" if fmt == "csv" else fmt]
        tmp = settings.data_dir / "files" / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        p = tmp / f"{uuid7()}.out"

        async def noprog(_x: int) -> None:
            return None
        n = await writer(p, ds, {}, noprog)
        data = p.read_bytes()
        p.unlink(missing_ok=True)
        nm = f"{name}_{today:%Y%m%d}.{e}"
        item = FileExchangeItem(id=uuid7(), company_id=ctx.company_id, direction="out", kind="report", format=fmt, filename=nm, file_key=store.put(f"exchange/{ctx.company_id}/out/{uuid7()}-{nm}", data), status="processed", size_bytes=len(data),
                                rows_total=n, rows_ok=n, created_by=ctx.user_id)
        db.add(item)
    a.last_sync_at = utcnow()
    return {"app": name, "file": _view(item)}
