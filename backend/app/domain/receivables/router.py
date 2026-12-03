"""Receivables (REC-01..05): lockbox, remote deposit capture, incoming payments, virtual accounts, invoice matching."""
from __future__ import annotations

import csv
import io
from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import BigInteger, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.transactions import service as tsvc
from app.models.accounts import Account, Transaction
from app.models.identity import LegalEntity
from app.models.ops import LockboxBatch, LockboxItem, OpenInvoice, RdcDeposit, RdcItem, ReceivableMatch, VirtualAccount
from app.simulators import core_banking
from app.simulators.images import check_png

router = APIRouter(tags=["receivables"])
D = Decimal


async def _acct(db: AsyncSession, ctx: Ctx, aid: str, perm: str) -> Account:
    a = await db.get(Account, aid)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Account not found.")
    ctx.need(perm, a.id)
    return a


# ================================================================ lockbox (REC-01)
@router.get("/lockbox/batches")
async def batches(account_id: str | None = None, date_from: str | None = None, date_to: str | None = None, exceptions_only: bool = False, limit: int = Query(100, le=500),
                  ctx: Ctx = Depends(require("lockbox.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(LockboxBatch).where(LockboxBatch.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(LockboxBatch.account_id == account_id)
    if date_from:
        stmt = stmt.where(LockboxBatch.batch_date >= date_from)
    if date_to:
        stmt = stmt.where(LockboxBatch.batch_date <= date_to)
    if exceptions_only:
        stmt = stmt.where(LockboxBatch.exception_count > 0)
    rows = (await db.scalars(stmt.order_by(LockboxBatch.batch_date.desc(), LockboxBatch.batch_number).limit(limit))).all()
    return {"items": [to_dict(b) for b in rows], "totals": {"items": sum(b.item_count for b in rows), "amount": format(sum((b.total for b in rows), D(0)), "f")}}


@router.get("/lockbox/batches/{bid}")
async def batch_detail(bid: str, ctx: Ctx = Depends(require("lockbox.view")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, LockboxBatch, bid)
    items = (await db.scalars(select(LockboxItem).where(LockboxItem.batch_id == b.id).order_by(LockboxItem.sequence))).all()
    return {**to_dict(b), "items": [to_dict(i, exclude={"image_front_key", "image_back_key", "remittance_image_key"}) | {"has_remittance": i.remittance_image_key is not None or bool(i.invoice_numbers)} for i in items]}


@router.get("/lockbox/items/{iid}/image")
async def item_image(iid: str, kind: str = Query("front", pattern="^(front|back|remittance)$"), ctx: Ctx = Depends(require("lockbox.view")), db: AsyncSession = Depends(get_db, scope="function")):
    i = await get_scoped(db, ctx, LockboxItem, iid)
    b = await db.get(LockboxBatch, i.batch_id)
    a = await db.get(Account, b.account_id)
    le = await db.get(LegalEntity, a.legal_entity_id)
    if kind == "remittance":
        png = check_png("front", i.check_number or "0", "0", i.payer_name or "", "REMITTANCE ADVICE", b.batch_date, "", "", ", ".join(i.invoice_numbers or []) or "NO REMITTANCE", "remittance")
    else:
        png = check_png(kind, i.check_number or "0", format(i.amount, "f"), le.name if le else "", i.payer_name or "", b.batch_date, "021000021", "0000000000", "", "check")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})


class LbDecision(BaseModel):
    decision: str = Field(pattern="^(apply|reject|hold)$")
    note: str | None = Field(default=None, max_length=200)


@router.post("/lockbox/items/{iid}/decision")
async def lb_decide(iid: str, body: LbDecision, ctx: Ctx = Depends(require("lockbox.decision")), db: AsyncSession = Depends(get_db, scope="function")):
    """Client decisioning for exceptions (unmatched / missing remittance)."""
    i = await get_scoped(db, ctx, LockboxItem, iid)
    if i.remittance_status == "matched":
        raise AppError("INVALID_TRANSITION", "This item is not an exception.")
    if i.decision in ("apply", "reject"):
        raise AppError("ALREADY_ACTIONED", "A decision was already made for this item.")
    if body.decision == "reject" and not body.note:
        raise AppError("VALIDATION_ERROR", "Give a reason for rejecting the item.")
    i.decision, i.decision_note = body.decision, body.note
    b = await db.get(LockboxBatch, i.batch_id)
    if body.decision != "hold":
        left = await db.scalar(select(func.count()).select_from(LockboxItem).where(LockboxItem.batch_id == b.id, LockboxItem.remittance_status != "matched", LockboxItem.decision.is_(None) | (LockboxItem.decision == "hold"), LockboxItem.id != i.id))
        b.exception_count = left or 0
    await audit(db, ctx, "lockbox.decision", "lockbox_item", i.id, after=body.model_dump())
    return to_dict(i, exclude={"image_front_key", "image_back_key", "remittance_image_key"})


@router.get("/lockbox/export")
async def lb_export(batch_id: str, format: str = Query("csv", pattern="^(csv|bai2)$"), ctx: Ctx = Depends(require("lockbox.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ERP export: CSV or BAI2 lockbox records (type 88 detail lines)."""
    b = await get_scoped(db, ctx, LockboxBatch, batch_id)
    items = (await db.scalars(select(LockboxItem).where(LockboxItem.batch_id == b.id).order_by(LockboxItem.sequence))).all()
    if format == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["lockbox", "batch_date", "batch", "seq", "payer", "check_number", "amount", "invoices", "remittance_status", "decision"])
        for i in items:
            w.writerow([b.lockbox_number, b.batch_date, b.batch_number, i.sequence, i.payer_name, i.check_number, format_amount(i.amount), ";".join(i.invoice_numbers or []), i.remittance_status, i.decision or ""])
        return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="lockbox_{b.batch_date}_{b.batch_number}.csv"'})
    lines = [f"02,{b.lockbox_number},{b.batch_date.replace('-', '')},{b.batch_number},{b.item_count},{int(b.total * 100)}/"]
    for i in items:
        lines.append(f"16,142,{int(i.amount * 100)},0,{i.check_number or ''},{'/'.join(i.invoice_numbers or [])}/")
        lines.append(f"88,PAYER={i.payer_name},STATUS={i.remittance_status}/")
    lines.append(f"98,{int(b.total * 100)},{b.item_count},{len(lines)}/")
    return Response("\n".join(lines) + "\n", media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="lockbox_{b.batch_date}_{b.batch_number}.bai"'})


def format_amount(v: D) -> str:
    return format(v, "f")


# ================================================================ RDC (REC-02)
class RdcItemIn(BaseModel):
    check_number: str = Field(min_length=1, max_length=12)
    amount: str
    car_amount: str | None = None  # courtesy amount recognised
    lar_amount: str | None = None  # legal amount recognised
    micr: str | None = None


class RdcIn(BaseModel):
    account_id: str
    items: list[RdcItemIn] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=200)


RDC_DAILY_LIMIT = D(250000)
RDC_ITEM_LIMIT = D(50000)


@router.get("/rdc/limits")
async def rdc_limits(ctx: Ctx = Depends(require("rdc.view")), db: AsyncSession = Depends(get_db, scope="function")):
    today = clock.today().isoformat()
    used = await db.scalar(select(func.coalesce(func.sum(RdcDeposit.total), 0)).where(RdcDeposit.company_id.in_(ctx.company_ids), RdcDeposit.deposit_date == today, RdcDeposit.status != "rejected"))
    return {"daily_limit": format(RDC_DAILY_LIMIT, "f"), "item_limit": format(RDC_ITEM_LIMIT, "f"), "used_today": format(D(used or 0), "f")}


@router.get("/rdc/deposits")
async def rdc_list(account_id: str | None = None, status: str | None = None, ctx: Ctx = Depends(require("rdc.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(RdcDeposit).where(RdcDeposit.company_id.in_(ctx.company_ids))
    if account_id:
        stmt = stmt.where(RdcDeposit.account_id == account_id)
    if status:
        stmt = stmt.where(RdcDeposit.status == status)
    return {"items": [to_dict(d) for d in (await db.scalars(stmt.order_by(RdcDeposit.deposit_date.desc(), RdcDeposit.created_at.desc()).limit(200))).all()]}


@router.get("/rdc/deposits/{did}")
async def rdc_detail(did: str, ctx: Ctx = Depends(require("rdc.view")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await get_scoped(db, ctx, RdcDeposit, did)
    items = (await db.scalars(select(RdcItem).where(RdcItem.deposit_id == d.id))).all()
    return {**to_dict(d), "items": [to_dict(i, exclude={"image_front_key", "image_back_key"}) | {"car_lar_mismatch": i.car_amount is not None and i.lar_amount is not None and i.car_amount != i.lar_amount} for i in items]}


@router.post("/rdc/deposits")
async def rdc_create(body: RdcIn, ctx: Ctx = Depends(require("rdc.initiate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Duplicate detection (same check number and amount on this account), CAR/LAR mismatch flagging, item and daily limits."""
    a = await _acct(db, ctx, body.account_id, "rdc.initiate")
    if a.status != "open" or a.currency != "USD" or a.account_type != "demand_deposit":
        raise AppError("VALIDATION_ERROR", "Choose an open USD checking account for the deposit.")
    today = clock.today().isoformat()
    parsed = []
    total = D(0)
    for n, it in enumerate(body.items, start=1):
        try:
            amt = D(it.amount)
            car = D(it.car_amount) if it.car_amount else None
            lar = D(it.lar_amount) if it.lar_amount else None
        except ArithmeticError:
            raise AppError("VALIDATION_ERROR", f"Item {n}: amount is not a number.") from None
        if amt <= 0:
            raise AppError("VALIDATION_ERROR", f"Item {n}: amount must be greater than zero.")
        if amt > RDC_ITEM_LIMIT:
            raise AppError("LIMIT_EXCEEDED", f"Item {n}: {amt:,.2f} is over the single-item limit of {RDC_ITEM_LIMIT:,.0f}.")
        parsed.append((it, amt, car, lar))
        total += amt
    used = D(await db.scalar(select(func.coalesce(func.sum(RdcDeposit.total), 0)).where(RdcDeposit.company_id.in_(ctx.company_ids), RdcDeposit.deposit_date == today, RdcDeposit.status != "rejected")) or 0)
    if used + total > RDC_DAILY_LIMIT:
        raise AppError("LIMIT_EXCEEDED", f"This deposit would take today's remote deposits to {used + total:,.2f}, over the daily limit of {RDC_DAILY_LIMIT:,.0f}.")
    n_num = (await db.scalar(select(func.count()).select_from(RdcDeposit))) or 0
    dep = RdcDeposit(id=uuid7(), company_id=a.company_id, account_id=a.id, deposit_date=today, total=total, item_count=len(parsed), status="received", reference=f"RDC-{n_num + 1:06d}", note=body.note, created_by=ctx.user_id)
    db.add(dep)
    await db.flush()
    dup_n = mism = 0
    for it, amt, car, lar in parsed:
        dup = await db.scalar(select(RdcItem.id).where(RdcItem.company_id == a.company_id, RdcItem.check_number == it.check_number, RdcItem.amount == amt, RdcItem.status != "rejected").limit(1))
        st = "rejected" if dup else ("review" if (car is not None and lar is not None and car != lar) else "accepted")
        dup_n += 1 if dup else 0
        mism += 1 if st == "review" else 0
        db.add(RdcItem(id=uuid7(), company_id=a.company_id, deposit_id=dep.id, check_number=it.check_number, amount=amt, car_amount=car, lar_amount=lar, micr=it.micr, duplicate=bool(dup), status=st))
    accepted = sum((amt for (it, amt, car, lar) in parsed), D(0))
    ok_total = D(0)
    for (it, amt, car, lar), _ in zip(parsed, range(len(parsed)), strict=False):
        pass
    rows = (await db.scalars(select(RdcItem).where(RdcItem.deposit_id == dep.id))).all()
    ok_total = sum((r.amount for r in rows if r.status == "accepted"), D(0))
    dep.status = "rejected" if not any(r.status != "rejected" for r in rows) else "review" if mism else "accepted"
    if ok_total > 0:  # accepted items credit as float (RDC check availability: next business day)
        await core_banking.post(db, account_id=a.id, dc="C", amount=ok_total, rail="rdc", bai_code="142", description=f"REMOTE DEPOSIT {dep.reference}", status="float", float_days=1, category="Deposit", customer_ref=dep.reference)
    await audit(db, ctx, "rdc.deposit", "rdc_deposit", dep.id, after={"reference": dep.reference, "items": len(parsed), "duplicates": dup_n, "review": mism})
    _ = accepted
    return {**to_dict(dep), "duplicates": dup_n, "needs_review": mism, "credited": format(ok_total, "f")}


# ================================================================ incoming payments (REC-03)
class IncomingQ(BaseModel):
    account_ids: list[str] = []
    rails: list[str] = ["ach", "wire", "intl_wire", "rtp", "fednow"]
    date: dict | None = None
    amount_min: str | None = None
    counterparty: str | None = None
    limit: int = 100
    cursor: str | None = None


@router.post("/incoming-payments/search")
async def incoming(body: IncomingQ, ctx: Ctx = Depends(require("receivables.view")), db: AsyncSession = Depends(get_db, scope="function")):
    f: dict = {"rails": body.rails, "dc": "C"}
    for k in ("account_ids", "date", "amount_min", "counterparty"):
        v = getattr(body, k)
        if v:
            f[k if k != "counterparty" else "counterparty"] = v
    return await tsvc.search(db, ctx, {"filters": f, "limit": body.limit, "cursor": body.cursor, "with_total": True})


# ================================================================ virtual accounts (REC-04)
class VaIn(BaseModel):
    parent_account_id: str
    name: str = Field(min_length=2, max_length=80)
    purpose: str | None = Field(default=None, max_length=120)
    reference: str | None = Field(default=None, max_length=40)


@router.get("/virtual-accounts")
async def va_list(parent_account_id: str | None = None, ctx: Ctx = Depends(require("virtual.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(VirtualAccount).where(VirtualAccount.company_id.in_(ctx.company_ids))
    if parent_account_id:
        stmt = stmt.where(VirtualAccount.parent_account_id == parent_account_id)
    return {"items": [to_dict(v) for v in (await db.scalars(stmt.order_by(VirtualAccount.name))).all()]}


@router.post("/virtual-accounts")
async def va_create(body: VaIn, ctx: Ctx = Depends(require("virtual.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await _acct(db, ctx, body.parent_account_id, "virtual.edit")
    n = (await db.scalar(select(func.count()).select_from(VirtualAccount).where(VirtualAccount.parent_account_id == a.id))) or 0
    v = VirtualAccount(id=uuid7(), company_id=a.company_id, parent_account_id=a.id, virtual_number=f"{a.account_number_last4}{n + 1:06d}{uuid7()[-2:]}".upper(), name=body.name, purpose=body.purpose, reference=body.reference,
                       status="active", balance=D(0), received_ytd=D(0), created_by=ctx.user_id)
    db.add(v)
    await audit(db, ctx, "virtual_account.created", "virtual_account", v.id, after=body.model_dump())
    return to_dict(v)


class VaCredit(BaseModel):
    amount: str
    payer: str = "Customer"


@router.post("/virtual-accounts/{vid}/receive")
async def va_receive(vid: str, body: VaCredit, ctx: Ctx = Depends(require("virtual.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated incoming credit to the virtual number: posts to the physical account auto-tagged with the virtual account."""
    v = await get_scoped(db, ctx, VirtualAccount, vid)
    if v.status != "active":
        raise AppError("INVALID_TRANSITION", "This virtual account is closed.")
    try:
        amt = D(body.amount)
    except ArithmeticError:
        raise AppError("VALIDATION_ERROR", "Enter a valid amount.") from None
    if amt <= 0:
        raise AppError("VALIDATION_ERROR", "Amount must be greater than zero.")
    t = await core_banking.post(db, account_id=v.parent_account_id, dc="C", amount=amt, rail="ach", bai_code="165", description=f"ACH CREDIT {body.payer.upper()} VA {v.virtual_number}", counterparty_name=body.payer,
                                customer_ref=v.virtual_number, category="Receipt", sec_code="CCD")
    v.balance += amt
    v.received_ytd += amt
    return {"transaction_id": t.id, "balance": format(v.balance, "f")}


@router.post("/virtual-accounts/{vid}/close")
async def va_close(vid: str, ctx: Ctx = Depends(require("virtual.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    v = await get_scoped(db, ctx, VirtualAccount, vid)
    v.status = "closed"
    return to_dict(v)


@router.get("/virtual-accounts/reconciliation")
async def va_recon(parent_account_id: str | None = None, ctx: Ctx = Depends(require("virtual.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Per virtual account: credits found on the physical account by virtual number vs the tracked balance."""
    stmt = select(VirtualAccount).where(VirtualAccount.company_id.in_(ctx.company_ids))
    if parent_account_id:
        stmt = stmt.where(VirtualAccount.parent_account_id == parent_account_id)
    out = []
    for v in (await db.scalars(stmt)).all():
        n, total = (await db.execute(select(func.count(), func.coalesce(func.sum(type_coerce(Transaction.amount, BigInteger)), 0)).where(Transaction.account_id == v.parent_account_id, Transaction.customer_ref == v.virtual_number, Transaction.dc == "C"))).one()
        rec = D(total or 0) / 10000
        out.append({"id": v.id, "name": v.name, "virtual_number": v.virtual_number, "credits": n, "ledger_credits": format(rec, "f"), "tracked_balance": format(v.balance, "f"), "status": v.status})
    return {"items": out}


# ================================================================ invoice matching (REC-05)
@router.post("/receivables/invoices/upload")
async def upload_invoices(file: UploadFile = File(...), ctx: Ctx = Depends(require("receivables.match")), db: AsyncSession = Depends(get_db, scope="function")):
    """CSV columns: invoice_number, customer_name, amount, currency (optional), due_date."""
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    created, errors = 0, []
    for i, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        try:
            num = r["invoice_number"]
            if await db.scalar(select(OpenInvoice.id).where(OpenInvoice.company_id == ctx.company_id, OpenInvoice.invoice_number == num)):
                raise ValueError(f"Invoice {num} already exists.")
            amt = D(r["amount"].replace(",", ""))
            if amt <= 0:
                raise ValueError("Amount must be greater than zero.")
            due = r.get("due_date") or clock.today().isoformat()
            db.add(OpenInvoice(id=uuid7(), company_id=ctx.company_id, invoice_number=num, customer_name=r["customer_name"], amount=amt, currency=(r.get("currency") or "USD").upper(), due_date=due, status="open", created_by=ctx.user_id))
            created += 1
        except (KeyError, ValueError, ArithmeticError) as e:
            errors.append({"row": i, "message": "Amount is not a number." if isinstance(e, ArithmeticError) else (f"Missing column {e}." if isinstance(e, KeyError) else str(e))})
    await audit(db, ctx, "receivables.invoices_uploaded", "open_invoice", None, after={"created": created, "errors": len(errors)})
    return {"created": created, "errors": errors}


@router.get("/receivables/invoices")
async def invoices(status: str | None = None, q: str | None = None, ctx: Ctx = Depends(require("receivables.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(OpenInvoice).where(OpenInvoice.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(OpenInvoice.status == status)
    if q:
        stmt = stmt.where(OpenInvoice.customer_name.ilike(f"%{q}%") | (OpenInvoice.invoice_number == q))
    rows = (await db.scalars(stmt.order_by(OpenInvoice.due_date).limit(500))).all()
    return {"items": [to_dict(r) for r in rows]}


def _score(inv: OpenInvoice, t: Transaction) -> tuple[int, str]:
    """Match by exact amount, invoice number in the remittance text, and payer name similarity."""
    from rapidfuzz import fuzz

    sc, why = 0, []
    text = f"{t.remittance_text or ''} {t.description or ''} {t.customer_ref or ''}".upper()
    if inv.invoice_number.upper() in text:
        sc += 60
        why.append("reference")
    if t.amount == inv.amount:
        sc += 30
        why.append("amount")
    pn = fuzz.token_set_ratio((t.counterparty_name or "").lower(), inv.customer_name.lower())
    if pn >= 85:
        sc += 15
        why.append("payer")
    return min(sc, 100), "+".join(why)


@router.post("/receivables/match/run")
async def match_run(days: int = Query(30, ge=1, le=120), ctx: Ctx = Depends(require("receivables.match")), db: AsyncSession = Depends(get_db, scope="function")):
    """Auto-match receipts to open invoices by amount, reference and payer; 90+ confidence matches automatically, 60-89 are suggestions."""
    since = (clock.today() - timedelta(days=days)).isoformat()
    invs = (await db.scalars(select(OpenInvoice).where(OpenInvoice.company_id.in_(ctx.company_ids), OpenInvoice.status == "open"))).all()
    if not invs:
        return {"matched": 0, "suggested": 0}
    matched = {m.transaction_id for m in (await db.scalars(select(ReceivableMatch).where(ReceivableMatch.company_id.in_(ctx.company_ids), ReceivableMatch.status.in_(("matched", "suggested"))))).all()}
    txns = (await db.scalars(select(Transaction).where(Transaction.company_id.in_(ctx.company_ids), Transaction.dc == "C", Transaction.posted_date >= since, Transaction.rail.in_(("ach", "wire", "intl_wire", "rtp", "fednow", "lockbox", "check_deposit")),
                                                      Transaction.status == "posted").order_by(Transaction.posted_date.desc()).limit(3000))).all()
    auto = sug = 0
    for t in txns:
        if t.id in matched:
            continue
        best = max(((_score(i, t), i) for i in invs if i.status == "open"), key=lambda x: x[0][0], default=None)
        if best is None or best[0][0] < 60:
            continue
        (sc, why), inv = best
        status = "matched" if sc >= 90 else "suggested"
        db.add(ReceivableMatch(id=uuid7(), company_id=inv.company_id, transaction_id=t.id, invoice_id=inv.id, confidence=sc, method=why, status=status))
        if status == "matched":
            inv.status = "paid"
            auto += 1
        else:
            sug += 1
    return {"matched": auto, "suggested": sug}


@router.get("/receivables/matches")
async def matches(status: str | None = None, ctx: Ctx = Depends(require("receivables.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ReceivableMatch, OpenInvoice, Transaction).join(OpenInvoice, OpenInvoice.id == ReceivableMatch.invoice_id).join(Transaction, Transaction.id == ReceivableMatch.transaction_id).where(ReceivableMatch.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(ReceivableMatch.status == status)
    rows = (await db.execute(stmt.order_by(ReceivableMatch.confidence.desc()).limit(300))).all()
    return {"items": [{**to_dict(m), "invoice_number": i.invoice_number, "customer": i.customer_name, "invoice_amount": format(i.amount, "f"), "payer": t.counterparty_name, "amount": format(t.amount, "f"), "posted_date": t.posted_date} for m, i, t in rows]}


@router.get("/receivables/unmatched")
async def unmatched(ctx: Ctx = Depends(require("receivables.view")), db: AsyncSession = Depends(get_db, scope="function")):
    used = select(ReceivableMatch.transaction_id).where(ReceivableMatch.company_id.in_(ctx.company_ids), ReceivableMatch.status.in_(("matched", "suggested")))
    since = (clock.today() - timedelta(days=30)).isoformat()
    rows = (await db.scalars(select(Transaction).where(Transaction.company_id.in_(ctx.company_ids), Transaction.dc == "C", Transaction.posted_date >= since, Transaction.rail.in_(("ach", "wire", "intl_wire", "rtp", "fednow", "lockbox")),
                                                      Transaction.status == "posted", Transaction.id.notin_(used)).order_by(Transaction.posted_date.desc()).limit(200))).all()
    return {"items": [{"id": t.id, "date": t.posted_date, "payer": t.counterparty_name, "amount": format(t.amount, "f"), "rail": t.rail, "reference": t.customer_ref or t.remittance_text} for t in rows]}


class ManualMatch(BaseModel):
    transaction_id: str
    invoice_id: str


@router.post("/receivables/matches")
async def manual_match(body: ManualMatch, ctx: Ctx = Depends(require("receivables.match")), db: AsyncSession = Depends(get_db, scope="function")):
    inv = await get_scoped(db, ctx, OpenInvoice, body.invoice_id)
    t = await db.get(Transaction, body.transaction_id)
    if t is None or t.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Transaction not found.")
    if inv.status == "paid":
        raise AppError("CONFLICT", "That invoice is already paid.")
    ex = await db.scalar(select(ReceivableMatch).where(ReceivableMatch.transaction_id == t.id, ReceivableMatch.invoice_id == inv.id))
    if ex is None:
        ex = ReceivableMatch(id=uuid7(), company_id=inv.company_id, transaction_id=t.id, invoice_id=inv.id, confidence=100, method="manual", status="matched")
        db.add(ex)
    ex.status, ex.method = "matched", "manual"
    inv.status = "paid" if t.amount >= inv.amount else "partial"
    await audit(db, ctx, "receivables.manual_match", "receivable_match", ex.id, after=body.model_dump())
    return to_dict(ex)


@router.post("/receivables/matches/{mid}/confirm")
async def confirm_match(mid: str, accept: bool = True, ctx: Ctx = Depends(require("receivables.match")), db: AsyncSession = Depends(get_db, scope="function")):
    m = await get_scoped(db, ctx, ReceivableMatch, mid)
    if m.status != "suggested":
        raise AppError("INVALID_TRANSITION", "Only suggested matches can be confirmed or declined.")
    inv = await db.get(OpenInvoice, m.invoice_id)
    m.status = "matched" if accept else "rejected"
    if accept:
        inv.status = "paid"
    return to_dict(m)


@router.get("/receivables/export")
async def rec_export(ctx: Ctx = Depends(require("receivables.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Post results export (CSV) for the ERP."""
    rows = (await db.execute(select(ReceivableMatch, OpenInvoice, Transaction).join(OpenInvoice, OpenInvoice.id == ReceivableMatch.invoice_id).join(Transaction, Transaction.id == ReceivableMatch.transaction_id).where(
        ReceivableMatch.company_id.in_(ctx.company_ids), ReceivableMatch.status == "matched"))).all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["invoice_number", "customer", "invoice_amount", "receipt_date", "receipt_amount", "payer", "method", "confidence"])
    for m, i, t in rows:
        w.writerow([i.invoice_number, i.customer_name, format(i.amount, "f"), t.posted_date, format(t.amount, "f"), t.counterparty_name, m.method, m.confidence])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="receivables_matches.csv"'})
