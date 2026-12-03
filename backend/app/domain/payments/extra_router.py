"""Batches, imports (+profiles), FX and request-for-payment endpoints. SPEC 9.1: /payment-batches, /payment-imports, /import-profiles, /fx/*, /rfp."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core import registries as R
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db, get_db_write
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.events import bus
from app.core.filestore import store
from app.core.http import conv, to_dict
from app.core.types import utcnow, uuid7
from app.domain.payments import batches, imports, rules, service as svc
from app.models.accounts import Account, AccountBalance
from app.models.ops import ForecastEntry
from app.models.payments import FileImport, FxDeal, FxQuote, ImportProfile, Payment, PaymentBatch, RfpRequest
from app.simulators.fx import rates
from app.workers.jobs import run_tracked

router = APIRouter(tags=["payments-extra"])


# =================================================== batches ===========================================================================
class BatchIn(BaseModel):
    name: str | None = None
    common: dict
    entries: list[dict]
    skip_errors: bool = False
    submit: bool = False


@router.post("/payment-batches")
async def create_batch(body: BatchIn, request: Request, ctx: Ctx = Depends(require("payments.batch")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAY-04: ACH batch with many entries / wire batch up to 200 in one approval; grid entry with paste from Excel."""
    node = rules.tree_node(body.common["rail"], body.common["payment_type"], body.common.get("payment_subtype"))
    ctx.need(f"{node['permission']}.initiate", body.common.get("debit_account_id"))
    batch, errors = await batches.create_batch(db, ctx, body.name, body.entries, body.common, body.skip_errors)
    if body.submit:
        await batches.submit_batch(db, ctx, batch, request)
    return {"id": batch.id, "name": batch.name, "count": batch.count, "total": format(batch.total, "f"), "status": batch.status, "errors": errors}


@router.get("/payment-batches")
async def list_batches(status: str | None = None, limit: int = Query(100, le=500), ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(PaymentBatch).where(PaymentBatch.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(PaymentBatch.status == status)
    rows = (await db.scalars(stmt.order_by(PaymentBatch.created_at.desc()).limit(limit))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.get("/payment-batches/{bid}")
async def batch_detail(bid: str, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Batch view: batches with expandable entries (PAY-25)."""
    b = await get_scoped(db, ctx, PaymentBatch, bid)
    pays = (await db.scalars(select(Payment).where(Payment.batch_id == b.id).order_by(Payment.created_at).limit(2000))).all()
    st: dict[str, int] = {}
    for p in pays:
        st[p.status] = st.get(p.status, 0) + 1
    return {**to_dict(b), "status_counts": st, "entries": [{"id": p.id, "reference": p.reference, "payee": p.payee_name, "amount": format(p.amount, "f"), "currency": p.currency, "status": p.status,
                                                          "value_date": p.value_date} for p in pays]}


@router.post("/payment-batches/{bid}/submit")
async def submit_batch(bid: str, request: Request, ctx: Ctx = Depends(require("payments.batch")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, PaymentBatch, bid)
    await batches.submit_batch(db, ctx, b, request)
    return {"id": b.id, "status": b.status}


@router.post("/payment-batches/{bid}/release")
async def release_batch(bid: str, request: Request, ctx: Ctx = Depends(require("payments.view")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, PaymentBatch, bid)
    n = await batches.release_batch(db, ctx, b, request)
    return {"id": b.id, "released": n, "status": b.status}


@router.delete("/payment-batches/{bid}")
async def delete_batch(bid: str, ctx: Ctx = Depends(require("payments.batch")), db: AsyncSession = Depends(get_db, scope="function")):
    from app.domain.payments import statemachine as sm

    b = await get_scoped(db, ctx, PaymentBatch, bid)
    pays = (await db.scalars(select(Payment).where(Payment.batch_id == b.id))).all()
    if any(p.status != "DRAFT" for p in pays):
        raise AppError("INVALID_TRANSITION", "Only batches that are still drafts can be deleted.")
    for p in pays:
        await sm.transition(db, p, "DELETED", ctx.user.display_name, "Batch deleted", ctx=ctx)
    b.status = "DELETED"
    return {"ok": True}


# =================================================== imports ===========================================================================
@router.post("/payment-imports")
async def upload_import(request: Request, file: UploadFile = File(...), format: str | None = Form(None), debit_account_id: str | None = Form(None), profile_id: str | None = Form(None),
                        mapping: str | None = Form(None), ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Upload -> parse -> validate -> preview. Files above 2,000 rows are processed in the background with progress."""
    import json

    raw = await file.read()
    if len(raw) > 60_000_000:
        raise AppError("FILE_INVALID", "The file is larger than 60 MB.")
    text = raw.decode("utf-8-sig", errors="replace")
    fmt = format or imports.detect_format(file.filename or "upload", text[:600])
    if debit_account_id:
        a = await db.get(Account, debit_account_id)
        if a is None or a.company_id not in ctx.company_ids:
            raise AppError("NOT_FOUND", "Debit account not found.")
        ctx.need("payments.import", debit_account_id)
    elif fmt == "nacha":
        raise AppError("VALIDATION_ERROR", "Choose the debit account for this NACHA file.", {"fields": [{"field": "debit_account_id", "message": "Required"}]})
    key = store.put(f"uploads/{ctx.company_id}/{uuid7()}-{file.filename}", raw)
    imp = FileImport(id=uuid7(), company_id=ctx.company_id, kind="payments", format=fmt, filename=file.filename or "upload", file_key=key, status="validating", debit_account_id=debit_account_id,
                     profile_id=profile_id, created_by=ctx.user_id)
    db.add(imp)
    await db.flush()
    meta: dict = {}
    file_errs: list[dict] = []
    if fmt == "nacha":
        rows, file_errs = imports.parse_nacha_rows(text)
    elif fmt == "pain001":
        rows, file_errs = imports.parse_pain001_rows(raw)
    elif fmt == "csv":
        mp = json.loads(mapping) if mapping else await imports.make_profile_mapping(db, ctx, profile_id)
        rows, meta = imports.parse_csv(text, mp)
    elif fmt == "fixed":
        prof = await db.get(ImportProfile, profile_id) if profile_id else None
        layout = (prof.mapping_json.get("fixed") if prof else None) or (json.loads(mapping) if mapping else None)
        if not layout:
            raise AppError("VALIDATION_ERROR", "Fixed-width files need a layout: save an import profile with field positions.")
        rows = imports.parse_fixed(text, layout)
    else:
        raise AppError("FILE_INVALID", f"Unknown file format {fmt}.")
    if not rows and not file_errs:
        raise AppError("FILE_INVALID", "No payment rows were found in the file.", {"hint": "Check the format and the column mapping."})
    imp.rows_total = len(rows)
    imp.rows_json, imp.errors_json = rows, file_errs
    ctx_id = ctx.company_id
    if len(rows) > 2000:
        imp.status = "validating"
        jid = await run_tracked("payment_import", lambda progress: _process_async(imp.id, ctx.user_id, ctx_id, debit_account_id, progress), ctx.company_id, ctx.user_id, {"import_id": imp.id})
        await db.commit()
        return {"id": imp.id, "status": "validating", "job_id": jid, "rows_total": len(rows), "format": fmt}
    await imports.validate_rows(db, ctx, rows, debit_account_id)
    _finish(imp, rows, file_errs)
    await audit(db, ctx, "payment_import.uploaded", "file_import", imp.id, after={"file": imp.filename, "format": fmt, "rows": len(rows), "errors": imp.rows_error})
    return await _import_view(imp, 0, 200, False, meta)


def _finish(imp: FileImport, rows: list[dict], file_errs: list[dict]) -> None:
    sm = imports.summarize(rows)
    imp.rows_json, imp.errors_json = rows, file_errs
    imp.rows_ok, imp.rows_error, imp.rows_total = sm["rows_ok"], sm["rows_error"], sm["rows_total"]
    imp.status = "validated" if not file_errs or imp.rows_ok else "rejected"
    imp.progress = 100


async def _process_async(import_id: str, user_id: str, company_id: str, debit_account_id: str | None, progress) -> dict:  # noqa: ANN001
    from app.core.db import read_session, write_session
    from app.core.deps import build_ctx

    async with read_session() as s:
        imp = await s.get(FileImport, import_id)
        ctx = await build_ctx(s, user_id, company_id)
        rows = list(imp.rows_json)
        await imports.validate_rows(s, ctx, rows, debit_account_id, progress)
    async with write_session() as s:
        imp = await s.get(FileImport, import_id)
        _finish(imp, rows, imp.errors_json)
    bus.publish("file.processed", {"company_id": company_id, "user_id": user_id, "import_id": import_id})
    return {"import_id": import_id}


async def _import_view(imp: FileImport, offset: int, limit: int, only_errors: bool, meta: dict | None = None) -> dict:
    rows = imp.rows_json or []
    sel = [r for r in rows if (r["errors"] and not r["excluded"])] if only_errors else rows
    return {"id": imp.id, "filename": imp.filename, "format": imp.format, "status": imp.status, "rows_total": imp.rows_total, "rows_ok": imp.rows_ok, "rows_error": imp.rows_error,
            "progress": imp.progress, "file_errors": imp.errors_json, "rows": sel[offset:offset + limit], "meta": meta or {}, "next_offset": offset + limit if offset + limit < len(sel) else None}


@router.get("/payment-imports")
async def list_imports(ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(FileImport).where(FileImport.company_id.in_(ctx.company_ids), FileImport.kind == "payments").order_by(FileImport.created_at.desc()).limit(100))).all()
    return {"items": [to_dict(r, exclude={"rows_json", "errors_json", "file_key"}) for r in rows]}


@router.get("/payment-imports/{iid}")
async def get_import(iid: str, offset: int = 0, limit: int = Query(200, le=1000), only_errors: bool = False, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    imp = await get_scoped(db, ctx, FileImport, iid)
    return await _import_view(imp, offset, limit, only_errors)


class RowFix(BaseModel):
    fields: dict[str, Any]


@router.patch("/payment-imports/{iid}/rows/{row}")
async def fix_row(iid: str, row: int, body: RowFix, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Fix a row inline, then re-validate just that row."""
    imp = await get_scoped(db, ctx, FileImport, iid)
    if imp.status not in ("validated", "partially_rejected"):
        raise AppError("INVALID_TRANSITION", "This import can no longer be edited.")
    rows = [dict(r) for r in imp.rows_json]
    r = next((x for x in rows if x["row"] == row), None)
    if r is None:
        raise AppError("NOT_FOUND", "Row not found.")
    allowed = set(imports.STANDARD_FIELDS) | {"is_prenote"}
    for k, v in body.fields.items():
        if k not in allowed:
            raise AppError("VALIDATION_ERROR", f"Field {k} cannot be edited.")
        r[k] = v
    r["errors"] = []
    await imports.validate_rows(db, ctx, [r], imp.debit_account_id)
    imp.rows_json = rows
    sm = imports.summarize(rows)
    imp.rows_ok, imp.rows_error = sm["rows_ok"], sm["rows_error"]
    return r


@router.post("/payment-imports/{iid}/rows/{row}/exclude")
async def exclude_row(iid: str, row: int, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    imp = await get_scoped(db, ctx, FileImport, iid)
    rows = [dict(r) for r in imp.rows_json]
    for r in rows:
        if r["row"] == row:
            r["excluded"] = not r["excluded"]
    imp.rows_json = rows
    sm = imports.summarize(rows)
    imp.rows_ok, imp.rows_error = sm["rows_ok"], sm["rows_error"]
    return {"rows_ok": imp.rows_ok, "rows_error": imp.rows_error}


class ImportSubmit(BaseModel):
    debit_account_id: str | None = None
    value_date: date | None = None
    skip_errors: bool = False


@router.post("/payment-imports/{iid}/submit")
async def submit_import(iid: str, body: ImportSubmit, request: Request, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Creates batches grouped by payment type and date; each batch goes for approval as one item."""
    imp = await get_scoped(db, ctx, FileImport, iid)
    if imp.status != "validated":
        raise AppError("INVALID_TRANSITION", "This import is not ready to submit.")
    rows = [r for r in imp.rows_json if not r["excluded"]]
    bad = [r for r in rows if r["errors"]]
    if bad and not body.skip_errors:
        raise AppError("FILE_INVALID", f"{len(bad)} row(s) still have errors. Fix or exclude them, or choose to skip them.", {"rows_error": len(bad)})
    good = [r for r in rows if not r["errors"]]
    if not good:
        raise AppError("FILE_INVALID", "There are no valid rows to submit.")
    acct = body.debit_account_id or imp.debit_account_id
    if not acct:
        raise AppError("VALIDATION_ERROR", "Choose the debit account.")
    groups: dict[tuple, list[dict]] = {}
    for r in good:
        groups.setdefault((r["rail"], r["payment_type"], r["payment_subtype"], r.get("sec_code"), r.get("value_date") or (body.value_date.isoformat() if body.value_date else None), (r.get("currency") or "USD").upper(), r.get("charges")), []).append(r)
    made = []
    for (rail, ptype, sub, sec, vdate, ccy, charges), grp in groups.items():
        entries = []
        for r in grp:
            e: dict[str, Any] = {"amount": r["amount"], "remittance_text": r.get("remittance"), "customer_reference": (r.get("reference") or "")[:40] or None, "purpose_code": r.get("purpose_code"),
                                 "is_prenote": bool(r.get("is_prenote"))}
            if r.get("matched_payee_id"):
                e["payee_id"] = r["matched_payee_id"]
            else:
                e["one_time_payee"] = {"name": r["name"], "type": (r.get("payee_type") or "business"), "account_number": r.get("account_number"), "routing_number": r.get("routing_number"),
                                       "bic": r.get("bic"), "iban": r.get("iban"), "bank_name": r.get("bank_name"), "bank_country": r.get("bank_country") or "US", "country": r.get("bank_country") or "US", "email": r.get("email")}
            entries.append(e)
        common = {"rail": rail, "payment_type": ptype, "payment_subtype": sub, "debit_account_id": acct, "value_date": vdate, "currency": ccy, "charges": charges}
        batch, errs = await batches.create_batch(db, ctx, f"{imp.filename} - {ptype}/{sub}", entries, common, skip_errors=True)
        await db.execute(update(Payment).where(Payment.batch_id == batch.id).values(file_import_id=imp.id, entry_mode="import"))
        await batches.submit_batch(db, ctx, batch, request)
        made.append({"batch_id": batch.id, "count": batch.count, "errors": errs})
    imp.status = "submitted"
    await audit(db, ctx, "payment_import.submitted", "file_import", imp.id, after={"batches": len(made), "rows": len(good)})
    return {"id": imp.id, "status": imp.status, "batches": made}


class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    format: str = "csv"
    mapping: dict
    target: str = "payments"


@router.get("/import-profiles")
async def list_profiles(ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(ImportProfile).where(ImportProfile.company_id.in_(ctx.company_ids)).order_by(ImportProfile.name))).all()
    return {"items": [{**to_dict(r), "mapping": r.mapping_json} for r in rows], "standard_fields": imports.STANDARD_FIELDS}


@router.post("/import-profiles")
async def save_profile(body: ProfileIn, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    p = ImportProfile(id=uuid7(), company_id=ctx.company_id, name=body.name, format=body.format, mapping_json=body.mapping, target=body.target, created_by=ctx.user_id)
    db.add(p)
    return to_dict(p)


@router.put("/import-profiles/{pid}")
async def update_profile(pid: str, body: ProfileIn, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, ImportProfile, pid)
    p.name, p.format, p.mapping_json = body.name, body.format, body.mapping
    return to_dict(p)


@router.delete("/import-profiles/{pid}")
async def delete_profile(pid: str, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, ImportProfile, pid)
    await db.delete(p)
    return {"ok": True}


# =================================================== FX (6.6, PAY-15, LIQ-07) ==========================================================
@router.get("/fx/rates")
async def fx_rates(pairs: str | None = None, ctx: Ctx = Depends(require("fx.view"))):
    pl = pairs.split(",") if pairs else ["EUR/USD", "GBP/USD", "USD/JPY", "USD/INR", "USD/SGD", "USD/CAD", "AUD/USD", "USD/CHF", "USD/CNY", "USD/MXN"]
    out = []
    for p in pl:
        b, q = p.split("/")
        ccy = b if q == "USD" else q
        out.append({"pair": p, "rate": format(rates.rate(b, q), "f"), "change_pct": round(rates.change_pct(ccy) * (1 if q == "USD" else -1), 3)})
    return {"items": out, "as_of": clock.now().isoformat(), "indicative": True}


class QuoteIn(BaseModel):
    buy_currency: str
    sell_currency: str
    amount: str
    side: str = Field(default="buy", pattern="^(buy|sell)$")
    tenor: str = Field(default="SPOT", pattern="^(SPOT|1W|1M|3M|6M|12M)$")


@router.post("/fx/quotes")
async def fx_quote(body: QuoteIn, ctx: Ctx = Depends(require("fx.quote")), db: AsyncSession = Depends(get_db, scope="function")):
    """Firm quote valid 30 seconds with spread by client tier."""
    q = await rules.create_quote(db, ctx, body.buy_currency, body.sell_currency, Decimal(body.amount), body.side, body.tenor)
    await db.flush()
    return rules.quote_dict(q)


class DealIn(BaseModel):
    quote_id: str


@router.post("/fx/deals")
async def fx_book(body: DealIn, ctx: Ctx = Depends(require("fx.book")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await rules.book_deal(db, ctx, body.quote_id)
    await audit(db, ctx, "fx.deal_booked", "fx_deal", d.id, after={"reference": d.deal_reference, "pair": d.pair})
    return to_dict(d)


@router.get("/fx/deals")
async def fx_deals(status: str | None = None, ctx: Ctx = Depends(require("fx.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FxDeal).where(FxDeal.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(FxDeal.status == status)
    rows = (await db.scalars(stmt.order_by(FxDeal.value_date))).all()
    return {"items": [{**to_dict(r), "remaining": format(r.buy_amount - r.utilised_amount, "f"), "forward": r.tenor != "SPOT"} for r in rows]}


@router.get("/fx/exposure")
async def fx_exposure(ctx: Ctx = Depends(require("fx.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """LIQ-07: exposure by currency (balances + scheduled flows) and open forwards."""
    from app.domain.accounts import service as asvc

    tot = await asvc.totals(db, ctx, {})
    deals = (await db.scalars(select(FxDeal).where(FxDeal.company_id.in_(ctx.company_ids), FxDeal.status == "open"))).all()
    fwd: dict[str, Decimal] = {}
    for d in deals:
        fwd[d.buy_currency] = fwd.get(d.buy_currency, Decimal(0)) + (d.buy_amount - d.utilised_amount)
        fwd[d.sell_currency] = fwd.get(d.sell_currency, Decimal(0)) - d.sell_amount
    return {"base_currency": "USD", "exposures": [{**e, "forward_position": format(fwd.get(e["currency"], Decimal(0)), "f"),
                                                    "net_after_forwards": format(Decimal(e["current_ledger"]) + fwd.get(e["currency"], Decimal(0)), "f")} for e in tot["by_currency"] if e["currency"] != "USD"]}


# =================================================== request for payment (PAY-16, REC-07) ==============================================
class RfpOut(BaseModel):
    network: str = Field(default="RTP", pattern="^(RTP|FedNow)$")
    counterparty_name: str
    counterparty_account_last4: str | None = None
    account_id: str
    amount: str
    message: str | None = None
    expires_hours: int = Field(default=24, ge=1, le=168)


@router.get("/rfp")
async def list_rfp(direction: str | None = None, status: str | None = None, ctx: Ctx = Depends(require("rfp.view")), db: AsyncSession = Depends(get_db_write, scope="function")):
    stmt = select(RfpRequest).where(RfpRequest.company_id.in_(ctx.company_ids))
    if direction:
        stmt = stmt.where(RfpRequest.direction == direction)
    if status:
        stmt = stmt.where(RfpRequest.status == status)
    rows = (await db.scalars(stmt.order_by(RfpRequest.created_at.desc()).limit(200))).all()
    now = utcnow()
    for r in rows:
        if r.status == "pending" and r.expires_at and r.expires_at < now:
            r.status = "expired"
    return {"items": [to_dict(r, exclude={"details_json"}) for r in rows]}


@router.post("/rfp")
async def send_rfp(body: RfpOut, ctx: Ctx = Depends(require("rfp.send")), db: AsyncSession = Depends(get_db, scope="function")):
    """REC-07: request for payment sent via RTP/FedNow to a payer with expiry and status."""
    a = await db.get(Account, body.account_id)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Receiving account not found.")
    r = RfpRequest(id=uuid7(), company_id=ctx.company_id, direction="OUT", network=body.network, counterparty_name=body.counterparty_name, counterparty_account_last4=body.counterparty_account_last4,
                   account_id=a.id, amount=Decimal(body.amount), currency="USD", message=body.message, expires_at=utcnow() + timedelta(hours=body.expires_hours), status="pending",
                   reference=f"RFP-{uuid7()[-8:].upper()}", created_by=ctx.user_id)
    db.add(r)
    await audit(db, ctx, "rfp.sent", "rfp_request", r.id, after={"to": body.counterparty_name, "amount": body.amount})
    return to_dict(r, exclude={"details_json"})


class RfpPay(BaseModel):
    debit_account_id: str


@router.post("/rfp/{rid}/pay")
async def pay_rfp(rid: str, body: RfpPay, request: Request, ctx: Ctx = Depends(require("payments.instant.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Approve an inbound RfP: creates the instant payment and submits it (it still follows approvals and limits)."""
    r = await get_scoped(db, ctx, RfpRequest, rid)
    if r.direction != "IN" or r.status != "pending":
        raise AppError("INVALID_TRANSITION", "This request cannot be paid.")
    if r.expires_at and r.expires_at < utcnow():
        r.status = "expired"
        raise AppError("INVALID_TRANSITION", "This request has expired.")
    d = r.details_json or {}
    p, _w = await svc.create(db, ctx, {"rail": "instant", "payment_type": "rtp" if r.network == "RTP" else "fednow", "payment_subtype": "payment_against_rfp", "debit_account_id": body.debit_account_id,
                                       "amount": str(r.amount), "remittance_text": f"RfP {r.reference}: {r.message or ''}"[:140], "customer_reference": r.reference,
                                       "one_time_payee": {"name": r.counterparty_name, "type": "business", "account_number": d.get("account_number", "000123456789"),
                                                         "routing_number": d.get("routing_number", "021000021"), "bank_name": d.get("bank_name", "Counterparty bank"), "bank_country": "US"}})
    p = await svc.submit(db, ctx, p, request)
    r.status, r.payment_id = "paid", p.id
    await audit(db, ctx, "rfp.paid", "rfp_request", r.id, after={"payment": p.reference})
    return {"rfp": to_dict(r, exclude={"details_json"}), "payment": {"id": p.id, "reference": p.reference, "status": p.status}}


@router.post("/rfp/{rid}/decline")
async def decline_rfp(rid: str, ctx: Ctx = Depends(require("rfp.send")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, RfpRequest, rid)
    if r.direction != "IN" or r.status != "pending":
        raise AppError("INVALID_TRANSITION", "This request cannot be declined.")
    r.status = "declined"
    await audit(db, ctx, "rfp.declined", "rfp_request", r.id)
    return to_dict(r, exclude={"details_json"})


@router.post("/rfp/{rid}/cancel")
async def cancel_rfp(rid: str, ctx: Ctx = Depends(require("rfp.send")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, RfpRequest, rid)
    if r.direction != "OUT" or r.status != "pending":
        raise AppError("INVALID_TRANSITION", "This request cannot be cancelled.")
    r.status = "cancelled"
    return to_dict(r, exclude={"details_json"})


_ = (func, ForecastEntry, AccountBalance, FxQuote)
