"""Transactions endpoints (SPEC 9.1 TXNS): search, totals, analytics, detail, images, notes, tags, reconcile, dispute, saved searches and views."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.dates import DateSpec, resolve
from app.core.db import get_db
from app.core.deps import Ctx, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.messaging import service as msgs
from app.domain.transactions import service as svc
from app.models.accounts import Account, SavedSearch, SavedView, Transaction, TransactionNote, TransactionTag
from app.models.identity import Company, LegalEntity, User
from app.simulators.images import check_png

router = APIRouter(tags=["transactions"])
T = Transaction


class TxnSearch(BaseModel):
    filters: dict = {}
    sort: list[dict] | None = None
    limit: int = 100
    cursor: str | None = None
    with_total: bool = False
    running_balance: bool = False
    group_by: str | None = None
    group_limit: int = 500
    group_cursor: str | None = None
    kind: str | None = None
    granularity: str = "day"
    metric: str = "volume"
    top: int = 10


@router.post("/transactions/search")
async def search(body: TxnSearch, ctx: Ctx = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Server-side, cursor-paginated, 7 years, no result cap (TXN-01)."""
    return await svc.search(db, ctx, body.model_dump())


@router.post("/transactions/totals")
async def totals(body: TxnSearch, ctx: Ctx = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await svc.totals(db, ctx, body.model_dump())


@router.post("/transactions/analytics")
async def analytics(body: TxnSearch, ctx: Ctx = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await svc.analytics(db, ctx, body.model_dump())


@router.get("/transactions/statement")
async def statement(account_id: str, preset: str | None = "last_month", date_from: str | None = None, date_to: str | None = None,
                    ctx: Ctx = Depends(require("transactions.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    lo, hi = resolve(DateSpec(preset=None if date_from else preset, from_date=date_from, to_date=date_to), int(ctx.setting("fiscal_year_start_month", 1)))
    return await svc.statement_view(db, ctx, account_id, lo, hi or clock.today())


@router.get("/transactions/checks/serial-gaps")
async def serial_gaps(account_id: str, ctx: Ctx = Depends(require("checks.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    """Checks view: missing serial numbers between the lowest and highest paid check on the account."""
    acct = await db.get(Account, account_id)
    if acct is None or acct.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    nums = sorted(int(n) for n in (await db.scalars(select(T.check_number).where(T.account_id == account_id, T.rail == "check_paid", T.check_number.is_not(None)))).all() if str(n).isdigit())
    gaps = []
    for a, b in zip(nums, nums[1:], strict=False):
        if b - a > 1 and b - a < 500:
            gaps.append({"from": a + 1, "to": b - 1, "missing": b - a - 1})
    return {"min": nums[0] if nums else None, "max": nums[-1] if nums else None, "paid": len(nums), "gaps": gaps[:500]}


@router.get("/transactions/{txn_id}")
async def detail(txn_id: str, ctx: Ctx = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """TXN-05: all fields, BAI2 code and description, addenda, remittance, images, related payment, dispute button."""
    t = await db.get(T, txn_id)
    if t is None or t.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    ctx.need("transactions.view", t.account_id)
    a = await db.get(Account, t.account_id)
    d = svc._txn_dict(t, a.nickname, a.account_number_last4)
    d["tags"] = (await db.scalars(select(TransactionTag.tag).where(TransactionTag.transaction_id == t.id))).all()
    notes = (await db.scalars(select(TransactionNote).where(TransactionNote.transaction_id == t.id).order_by(TransactionNote.created_at))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    d["notes"] = [{"id": n.id, "body": n.body, "author": names.get(n.author_id, "User"), "at": n.created_at.isoformat()} for n in notes]
    d["account_detail"] = {"id": a.id, "nickname": a.nickname, "currency": a.currency, "last4": a.account_number_last4, "bank_name": a.bank_name}
    d["bai"] = {"code": t.bai_type_code, "group": t.bai_group, "description": R.BAI2_CODES.get(t.bai_type_code, ("", "", ""))[1]}
    if t.related_payment_id:
        d["related_payment"] = {"id": t.related_payment_id, "link": f"/payments/{t.related_payment_id}"}
    return d


@router.get("/transactions/{txn_id}/images")
async def images(txn_id: str, side: str = Query("front", pattern="^(front|back)$"), ctx: Ctx = Depends(require("checks.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Simulated check image (front/back) generated with Pillow. <img src> can pass ?access_token= since headers are not available."""
    t = await db.get(T, txn_id)
    if t is None or t.company_id not in ctx.company_ids or not t.image_front_key:
        raise AppError("NOT_FOUND")
    ctx.need("checks.view", t.account_id)
    a = await db.get(Account, t.account_id)
    le = await db.get(LegalEntity, a.legal_entity_id)
    num = t.check_number or "0001"
    png = check_png(side, num, format(t.amount, "f"), t.counterparty_name or "", le.name if le else "", t.check_paid_date or t.posted_date, a.routing_number or "021000021",
                    f"{a.account_number_last4:>0}".zfill(10), (t.remittance_text or t.description or "")[:30],
                    "check" if t.rail == "check_paid" else "deposit")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.post("/transactions/{txn_id}/notes")
async def add_note(txn_id: str, body: NoteIn, ctx: Ctx = Depends(require("transactions.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await db.get(T, txn_id)
    if t is None or t.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    n = TransactionNote(id=uuid7(), company_id=t.company_id, transaction_id=t.id, author_id=ctx.user_id, body=body.body, created_by=ctx.user_id)
    db.add(n)
    t.has_note = True
    return {"id": n.id}


class BulkSel(BaseModel):
    transaction_ids: list[str] = []
    select_filters: dict | None = None  # "select all results" without loading them
    max_rows: int = 50000


async def _selection(db: AsyncSession, ctx: Ctx, sel: BulkSel) -> list[str]:
    if sel.select_filters is not None:
        stmt = await svc.apply_filters(db, ctx, select(T.id).select_from(T), sel.select_filters)
        return list((await db.scalars(stmt.limit(sel.max_rows))).all())
    ids = (await db.scalars(select(T.id).where(T.id.in_(sel.transaction_ids), T.company_id.in_(ctx.company_ids)))).all()
    return list(ids)


class TagIn(BulkSel):
    add: list[str] = []
    remove: list[str] = []
    note: str | None = None


@router.post("/transactions/tags")
async def tags(body: TagIn, ctx: Ctx = Depends(require("transactions.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """TXN-08/09: bulk tag and note, company-shared and searchable."""
    ids = await _selection(db, ctx, body)
    t_map = dict((await db.execute(select(T.id, T.company_id).where(T.id.in_(ids)))).all()) if ids else {}
    for tid in ids:
        for tag in body.add:
            db.add(TransactionTag(transaction_id=tid, tag=tag.strip()[:40], company_id=t_map[tid])) if not await db.get(TransactionTag, (tid, tag.strip()[:40])) else None
        for tag in body.remove:
            await db.execute(delete(TransactionTag).where(TransactionTag.transaction_id == tid, TransactionTag.tag == tag))
        if body.note:
            db.add(TransactionNote(id=uuid7(), company_id=t_map[tid], transaction_id=tid, author_id=ctx.user_id, body=body.note, created_by=ctx.user_id))
    if body.note and ids:
        await db.execute(T.__table__.update().where(T.id.in_(ids)).values(has_note=True))
    await audit(db, ctx, "transactions.tagged", "transaction", None, after={"count": len(ids), "add": body.add, "remove": body.remove})
    return {"updated": len(ids)}


class ReconIn(BulkSel):
    reconciled: bool = True


@router.post("/transactions/reconcile")
async def reconcile(body: ReconIn, ctx: Ctx = Depends(require("transactions.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    ids = await _selection(db, ctx, body)
    for i in range(0, len(ids), 500):
        await db.execute(T.__table__.update().where(T.id.in_(ids[i:i + 500])).values(reconciled=body.reconciled))
    await audit(db, ctx, "transactions.reconciled", "transaction", None, after={"count": len(ids), "reconciled": body.reconciled})
    return {"updated": len(ids)}


@router.post("/transactions/reconcile/match")
async def erp_match(file: UploadFile = File(...), account_ids: str | None = None, ctx: Ctx = Depends(require("transactions.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    """TXN-10: match uploaded ERP open items (CSV: reference, amount, [date]) to unreconciled transactions by amount and reference with a confidence score."""
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or not {"amount"} <= {c.lower().strip() for c in reader.fieldnames}:
        raise AppError("FILE_INVALID", "The CSV needs at least an 'amount' column (and ideally 'reference' and 'date').")
    suggestions, unmatched = [], []
    from rapidfuzz import fuzz

    for i, row in enumerate(reader, start=2):
        r = {k.lower().strip(): (v or "").strip() for k, v in row.items() if k}
        try:
            amt = Decimal(r["amount"].replace(",", ""))
        except Exception:  # noqa: BLE001
            unmatched.append({"row": i, "reason": "Amount is not a number", "item": r})
            continue
        stmt = select(T).where(T.company_id.in_(ctx.company_ids), T.reconciled.is_(False), T.status == "posted", T.amount == abs(amt))
        if account_ids:
            stmt = stmt.where(T.account_id.in_(account_ids.split(",")))
        cands = (await db.scalars(stmt.order_by(T.posted_date.desc()).limit(10))).all()
        best = None
        for t in cands:
            score = 60
            ref = r.get("reference", "")
            hay = " ".join(filter(None, [t.description, t.remittance_text, t.customer_ref, t.counterparty_name, t.check_number]))
            if ref:
                score += int(fuzz.partial_ratio(ref.lower(), hay.lower()) * 0.4)
            if r.get("date") and r["date"] <= (date.fromisoformat(t.posted_date) + timedelta(days=5)).isoformat() and r["date"] >= (date.fromisoformat(t.posted_date) - timedelta(days=10)).isoformat():
                score = min(score + 5, 100)
            if best is None or score > best[0]:
                best = (score, t)
        if best:
            suggestions.append({"row": i, "reference": r.get("reference"), "amount": format(amt, "f"), "confidence": best[0], "transaction": {
                "id": best[1].id, "posted_date": best[1].posted_date, "description": best[1].description, "amount": format(best[1].amount, "f")}})
        else:
            unmatched.append({"row": i, "reason": "No unreconciled transaction with this amount", "item": r})
    return {"suggestions": suggestions, "unmatched": unmatched, "matched": len(suggestions)}


class DisputeIn(BaseModel):
    reason: str = Field(min_length=3, max_length=400)


@router.post("/transactions/{txn_id}/dispute")
async def dispute(txn_id: str, body: DisputeIn, ctx: Ctx = Depends(require("transactions.dispute")), db: AsyncSession = Depends(get_db, scope="function")):
    """Opens a service request pre-filled with the transaction (TXN-05/08)."""
    t = await db.get(T, txn_id)
    if t is None or t.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    sr = await msgs.create_service_request(db, ctx, "transaction_inquiry", {"transaction_id": t.id, "date": t.posted_date, "amount": format(t.amount, "f"), "currency": t.currency,
                                                                           "description": t.description, "bank_ref": t.bank_ref, "reason": body.reason},
                                           subject=f"Transaction inquiry: {t.description[:60]}")
    t.dispute_open = True
    return {"service_request_id": sr.id, "reference": sr.reference, "crm_case": sr.crm_case_id}


@router.post("/transactions/{txn_id}/flag")
async def flag(txn_id: str, ctx: Ctx = Depends(require("transactions.edit")), db: AsyncSession = Depends(get_db, scope="function")):
    t = await db.get(T, txn_id)
    if t is None or t.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    t.flagged = not t.flagged
    return {"flagged": t.flagged}


# ----------------------------------------------- saved searches & views (TXN-03, TXN-07, ACCT-18, TXN-12, PAY-25) --------------------------
class SearchIn(BaseModel):
    screen: str
    name: str = Field(min_length=1, max_length=100)
    filters: dict = {}
    shared: bool = False
    is_default: bool = False
    schedule: dict | None = None


def _search_dict(r: SavedSearch, owner_names: dict) -> dict:
    return {**to_dict(r), "owner_name": owner_names.get(r.owner_user_id)}


@router.get("/saved-searches")
async def list_saved(screen: str, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view"])),
                     db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(SavedSearch).where(SavedSearch.company_id.in_(ctx.company_ids), SavedSearch.screen == screen,
                                                      or_(SavedSearch.owner_user_id == ctx.user_id, SavedSearch.shared.is_(True))).order_by(SavedSearch.name))).all()
    names = {u.id: u.display_name for u in (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    return {"items": [_search_dict(r, names) for r in rows]}


@router.post("/saved-searches")
async def create_saved(body: SearchIn, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view"])),
                       db: AsyncSession = Depends(get_db, scope="function")):
    if body.is_default:
        await db.execute(SavedSearch.__table__.update().where(SavedSearch.owner_user_id == ctx.user_id, SavedSearch.screen == body.screen).values(is_default=False))
    r = SavedSearch(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, screen=body.screen, name=body.name, filters_json=body.filters, shared=body.shared,
                    is_default=body.is_default, schedule_json=body.schedule, created_by=ctx.user_id)
    db.add(r)
    return to_dict(r)


@router.put("/saved-searches/{sid}")
async def update_saved(sid: str, body: SearchIn, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view"])),
                       db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(SavedSearch, sid)
    if r is None or r.company_id not in ctx.company_ids or (r.owner_user_id != ctx.user_id and not ctx.has("admin.settings.edit")):
        raise AppError("NOT_FOUND")
    if body.is_default:
        await db.execute(SavedSearch.__table__.update().where(SavedSearch.owner_user_id == ctx.user_id, SavedSearch.screen == r.screen).values(is_default=False))
    r.name, r.filters_json, r.shared, r.is_default, r.schedule_json = body.name, body.filters, body.shared, body.is_default, body.schedule
    return to_dict(r)


@router.delete("/saved-searches/{sid}")
async def delete_saved(sid: str, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view"])),
                       db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(SavedSearch, sid)
    if r is None or r.company_id not in ctx.company_ids or r.owner_user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(r)
    return {"ok": True}


class ViewIn(BaseModel):
    screen: str
    name: str = Field(min_length=1, max_length=100)
    config: dict = {}
    is_default: bool = False


@router.get("/saved-views")
async def list_views(screen: str, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view", "dashboard.view"])),
                     db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(SavedView).where(SavedView.user_id == ctx.user_id, SavedView.screen == screen).order_by(SavedView.name))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.put("/saved-views")
async def upsert_view(body: ViewIn, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view", "dashboard.view"])),
                      db: AsyncSession = Depends(get_db, scope="function")):
    """Column layouts, density, view type and filters saved per user per screen (TXN-07). Name 'default' stores the working layout."""
    r = await db.scalar(select(SavedView).where(SavedView.user_id == ctx.user_id, SavedView.screen == body.screen, SavedView.name == body.name))
    if body.is_default:
        await db.execute(SavedView.__table__.update().where(SavedView.user_id == ctx.user_id, SavedView.screen == body.screen).values(is_default=False))
    if r is None:
        r = SavedView(id=uuid7(), company_id=ctx.company_id, user_id=ctx.user_id, screen=body.screen, name=body.name, config_json=body.config, is_default=body.is_default)
        db.add(r)
    else:
        r.config_json, r.is_default = body.config, body.is_default
    return to_dict(r)


@router.delete("/saved-views/{vid}")
async def delete_view(vid: str, ctx: Ctx = Depends(require(any_of=["transactions.view", "payments.view", "pospay.view", "accounts.view", "reports.view", "dashboard.view"])),
                      db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(SavedView, vid)
    if r is None or r.user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(r)
    return {"ok": True}


_ = (Company, func, security)
