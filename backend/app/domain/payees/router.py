"""Payee endpoints (SPEC 9.1 PAYEES): CRUD, accounts, verify, import/export, approved banks, inbound payers."""
from __future__ import annotations

import csv
import io
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.core.audit import audit
from app.core.clock import clock
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.domain.payees import service as svc
from app.models.accounts import Transaction
from app.models.payments import ApprovedBank, BankDirectory, Payee, PayeeAccount, Payment
from app.simulators import verification

router = APIRouter(tags=["payees"])


class AccountIn(BaseModel):
    id: str | None = None
    rail_set: list[str] = ["ach_credit", "wire_domestic"]
    account_number: str | None = None
    routing_number: str | None = None
    bic: str | None = None
    iban: str | None = None
    local_clearing_code: str | None = None
    bank_name: str | None = None
    bank_country: str = "US"
    intermediary_bic: str | None = None
    currency: str = "USD"
    account_type: str = "checking"
    remove: bool = False


class PayeeIn(BaseModel):
    name: str = Field(min_length=2, max_length=140)
    type: str = Field(default="business", pattern="^(business|consumer)$")
    address: dict = {}
    email: str | None = None
    tax_id: str | None = None
    tags: list[str] = []
    default_rail: str | None = None
    country: str = "US"
    accounts: list[AccountIn] = []


class PayeePatch(BaseModel):
    name: str | None = None
    type: str | None = None
    address: dict | None = None
    email: str | None = None
    tax_id: str | None = None
    tags: list[str] | None = None
    default_rail: str | None = None
    accounts: list[AccountIn] | None = None


@router.get("/payees")
async def list_payees(q: str | None = None, type: str | None = None, status: str | None = None, rail: str | None = None, country: str | None = None,
                      tag: str | None = None, limit: int = Query(100, le=500), offset: int = 0, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(Payee).where(Payee.company_id.in_(ctx.company_ids), Payee.status != "deleted")
    if q:
        toks = [t for t in q.replace('"', " ").split() if t]
        if toks:
            fts = " ".join(f'"{t}"*' for t in toks)
            stmt = stmt.where(or_(Payee.name.ilike(f"%{q}%"), text("payee.rowid IN (SELECT rowid FROM payee_fts WHERE payee_fts MATCH :m)").bindparams(m=fts)))
    if type:
        stmt = stmt.where(Payee.type == type)
    if status:
        stmt = stmt.where(Payee.status == status)
    if country:
        stmt = stmt.where(Payee.country == country.upper())
    if tag:
        stmt = stmt.where(func.json_extract(Payee.tags_json, "$").like(f'%"{tag}"%'))
    if rail:
        stmt = stmt.where(Payee.id.in_(select(PayeeAccount.payee_id).where(func.json_extract(PayeeAccount.rail_set, "$").like(f'%"{rail}"%'), PayeeAccount.active.is_(True))))
    total = (await db.scalar(select(func.count()).select_from(stmt.subquery()))) or 0
    rows = (await db.scalars(stmt.order_by(Payee.name).limit(limit).offset(offset))).all()
    stats = await svc.usage_stats(db, ctx, [r.id for r in rows])
    return {"total": total, "items": [{**await svc.payee_dict(db, r), "usage": stats.get(r.id, {"payments": 0, "last_paid": None, "total_ytd": "0"})} for r in rows]}


@router.get("/payees/payers")
async def inbound_payers(limit: int = Query(100, le=500), ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAYEE-09: inbound payers list, built automatically from receipts; used for ACH debit authorisation and positive pay rules."""
    since = (clock.today() - timedelta(days=365)).isoformat()
    rows = (await db.execute(select(Transaction.counterparty_name, Transaction.rail, func.count(), func.max(Transaction.posted_date)).where(
        Transaction.company_id.in_(ctx.company_ids), Transaction.dc == "C", Transaction.posted_date >= since, Transaction.counterparty_name.is_not(None),
        Transaction.rail.in_(("ach", "wire", "intl_wire", "rtp", "fednow", "lockbox", "check_deposit"))).group_by(Transaction.counterparty_name, Transaction.rail)
        .order_by(func.count().desc()).limit(limit * 3))).all()
    by: dict[str, dict] = {}
    for name, rail, n, last in rows:
        e = by.setdefault(name, {"name": name, "rails": [], "count": 0, "last_received": last})
        e["rails"].append(rail)
        e["count"] += n
        e["last_received"] = max(e["last_received"], last)
    return {"items": sorted(by.values(), key=lambda x: -x["count"])[:limit]}


@router.post("/payees")
async def create_payee(body: PayeeIn, request: Request, ctx: Ctx = Depends(require("payees.create")), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "payee_create")  # PAYEE-03
    p, warns = await svc.create_payee(db, ctx, body.model_dump())
    return {**await svc.payee_dict(db, p), "warnings": warns}


@router.get("/payees/{pid}")
async def payee_detail(pid: str, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, Payee, pid)
    stats = await svc.usage_stats(db, ctx, [p.id])
    recent = (await db.scalars(select(Payment).where(Payment.payee_id == p.id).order_by(Payment.created_at.desc()).limit(10))).all()
    return {**await svc.payee_dict(db, p), "usage": stats.get(p.id, {"payments": 0, "last_paid": None, "total_ytd": "0"}), "pending_payload": (p.pending_change_json or {}).get("payload"),
            "recent_payments": [{"id": x.id, "reference": x.reference, "amount": format(x.amount, "f"), "currency": x.currency, "status": x.status, "value_date": x.value_date} for x in recent]}


@router.get("/payees/{pid}/review")
async def payee_review(pid: str, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-30: what an approver sees for a waiting recipient change: each field, before and after, with bank-detail changes marked and the cool-off that will follow."""
    p = await get_scoped(db, ctx, Payee, pid)
    if not p.pending_change_json:
        raise AppError("NOT_FOUND", "This recipient has no change waiting for approval.")
    return {"payee": p.name, **await svc.review(db, p)}


@router.patch("/payees/{pid}")
async def edit_payee(pid: str, body: PayeePatch, request: Request, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, Payee, pid)
    if p.status == "deleted":
        raise AppError("NOT_FOUND")
    payload = body.model_dump(exclude_unset=True)
    if any(k in payload for k in ("name", "email", "tax_id", "accounts", "address", "type")):
        await auth.require_step_up(db, request, ctx, "payee_edit")  # AUTH-03
    return await svc.request_edit(db, ctx, p, payload)


class StatusIn(BaseModel):
    action: str = Field(pattern="^(suspend|reactivate|delete)$")


@router.post("/payees/{pid}/status")
async def payee_status(pid: str, body: StatusIn, request: Request, ctx: Ctx = Depends(require("payees.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, Payee, pid)
    await auth.require_step_up(db, request, ctx, "payee_edit")
    if body.action == "delete":
        open_pay = await db.scalar(select(func.count()).select_from(Payment).where(Payment.payee_id == p.id, Payment.status.in_(("PENDING_APPROVAL", "APPROVED", "SCHEDULED", "PENDING_RELEASE"))))
        if open_pay:
            raise AppError("CONFLICT", f"{open_pay} payment(s) to this payee are still in progress. Cancel them first.")
        p.status = "deleted"
    elif body.action == "suspend":
        p.status = "suspended"
    else:
        if p.pending_change_json:
            raise AppError("CONFLICT", "Wait for the pending change to be approved first.")
        p.status = "active"
    await audit(db, ctx, f"payee.{body.action}", "payee", p.id)
    return {"status": p.status}


@router.post("/payees/{pid}/verify")
async def verify_payee(pid: str, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAYEE-04: simulated confirmation-of-payee; result stored and shown to approvers."""
    p = await get_scoped(db, ctx, Payee, pid)
    from app.core import security

    acct = (await db.scalars(select(PayeeAccount).where(PayeeAccount.payee_id == p.id, PayeeAccount.active.is_(True)))).first()
    num = security.decrypt(acct.account_number_enc) if acct and acct.account_number_enc else (acct.iban if acct else None)
    res = verification.verify(p.name, num, acct.routing_number if acct else None)
    p.verification_json = {**res, "at": utcnow().isoformat()}
    await audit(db, ctx, "payee.verified", "payee", p.id, after={"result": res["result"]})
    return p.verification_json


@router.post("/payees/import")
async def import_payees(request: Request, file: UploadFile = File(...), ctx: Ctx = Depends(require("payees.create")), db: AsyncSession = Depends(get_db, scope="function")):
    """PAYEE-07: CSV import. Columns: name,type,email,country,account_number,routing_number,bic,iban,bank_name,bank_country,rail_set. Rows with errors are reported, the rest go to approval."""
    await auth.require_step_up(db, request, ctx, "payee_create")
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    rows = list(csv.DictReader(io.StringIO(raw)))
    created, errors = 0, []
    for i, r in enumerate(rows, start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        if not r.get("name"):
            errors.append({"row": i, "message": "Name is required."})
            continue
        body = {"name": r["name"], "type": r.get("type") or "business", "email": r.get("email") or None, "country": r.get("country") or r.get("bank_country") or "US",
                "accounts": [{"account_number": r.get("account_number"), "routing_number": r.get("routing_number") or None, "bic": r.get("bic") or None, "iban": r.get("iban") or None,
                              "bank_name": r.get("bank_name") or None, "bank_country": r.get("bank_country") or "US",
                              "rail_set": [x for x in (r.get("rail_set") or "ach_credit|wire_domestic").split("|") if x]}] if (r.get("account_number") or r.get("iban")) else []}
        try:
            async with db.begin_nested():
                await svc.create_payee(db, ctx, body)
            created += 1
        except AppError as e:
            errors.append({"row": i, "message": e.message})
    await audit(db, ctx, "payee.imported", "payee", None, after={"created": created, "errors": len(errors)})
    return {"created": created, "errors": errors, "total_rows": len(rows)}


@router.get("/payees-export")
async def export_payees(ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Payee).where(Payee.company_id.in_(ctx.company_ids), Payee.status != "deleted").order_by(Payee.name))).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["name", "type", "status", "email", "country", "accounts", "tags"])
    for p in rows:
        accts = (await db.scalars(select(PayeeAccount).where(PayeeAccount.payee_id == p.id, PayeeAccount.active.is_(True)))).all()
        w.writerow([p.name, p.type, p.status, p.email or "", p.country, " | ".join(f"••••{a.last4} ({a.bank_name or a.routing_number or a.bic})" for a in accts), ",".join(p.tags_json or [])])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=payees.csv"})


# ------------------------------------------------ approved banks (PAYEE-02) ---------------------------------------------------
@router.get("/approved-banks")
async def approved_banks(status: str | None = None, ctx: Ctx = Depends(require("payees.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ApprovedBank).where(ApprovedBank.company_id.in_(ctx.company_ids))
    if status:
        stmt = stmt.where(ApprovedBank.status == status)
    rows = (await db.scalars(stmt.order_by(ApprovedBank.created_at.desc()))).all()
    return {"items": [to_dict(r) for r in rows]}


class BankReq(BaseModel):
    identifier: str
    identifier_type: str = Field(pattern="^(aba|bic)$")


@router.post("/approved-banks")
async def request_bank(body: BankReq, ctx: Ctx = Depends(require("banks.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """Manage banks: add a bank for payments; it needs separate approval (first-time setup for a new bank)."""
    bd = await db.scalar(select(BankDirectory).where(BankDirectory.identifier.like(f"{body.identifier[:9 if body.identifier_type == 'aba' else 8]}%"), BankDirectory.type == body.identifier_type))
    if bd is None:
        raise AppError("NOT_FOUND", "That bank is not in the bank directory. Check the routing number or BIC.")
    row = await svc.ensure_bank(db, ctx, {"routing_number": bd.identifier if bd.type == "aba" else None, "bic": bd.identifier if bd.type == "bic" else None,
                                          "bank_country": bd.country, "bank_name": bd.name})
    return to_dict(row)


@router.delete("/approved-banks/{bid}")
async def remove_bank(bid: str, ctx: Ctx = Depends(require("banks.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, ApprovedBank, bid)
    used = await db.scalar(select(func.count()).select_from(PayeeAccount).where(PayeeAccount.company_id == b.company_id, PayeeAccount.active.is_(True),
                                                                               or_(PayeeAccount.routing_number == b.bank_identifier, PayeeAccount.bic.like(f"{b.bank_identifier[:8]}%"))))
    if used:
        raise AppError("CONFLICT", f"{used} payee account(s) still use this bank.")
    await db.delete(b)
    await audit(db, ctx, "bank.removed", "approved_bank", bid)
    return {"ok": True}
