"""Catalogues and reference data for the UI (filters, views, date options, codes). SPEC 5.5, 7.4A, 7.5A, 7.7A."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, authenticated
from app.models.payments import BankDirectory
from app.models.platform import ReferenceCode

router = APIRouter(tags=["meta"])


@router.get("/meta/catalogues")
async def catalogues(ctx: Ctx = Depends(authenticated())):
    return registries.catalogues()


@router.get("/meta/reference/{kind}")
async def reference(kind: str, q: str | None = None, limit: int = Query(500, le=2000), ctx: Ctx = Depends(authenticated()),
                    db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(ReferenceCode).where(ReferenceCode.kind == kind)
    if q:
        stmt = stmt.where(ReferenceCode.name.ilike(f"%{q}%") | ReferenceCode.code.ilike(f"%{q}%"))
    rows = (await db.scalars(stmt.order_by(ReferenceCode.code).limit(limit))).all()
    return {"items": [{"code": r.code, "name": r.name, "group": r.group, **(r.extra_json or {})} for r in rows]}


@router.get("/search")
async def global_search(q: str = Query(min_length=2, max_length=80), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Top-bar search across what the user may see: accounts, payees, payments, transactions and help (read-only)."""
    from sqlalchemy import or_

    from app.domain.accounts import service as asvc
    from app.domain.transactions import service as tsvc
    from app.models.comms import HelpArticle
    from app.models.payments import Payee, Payment

    out: dict = {"query": q, "accounts": [], "payees": [], "payments": [], "transactions": [], "help": []}
    if ctx.has("accounts.view"):
        r = await asvc.search(db, ctx, {"filters": {"q": q}, "limit": 5, "balance_columns": ["current_available"]})
        out["accounts"] = [{"id": a["id"], "label": a["nickname"], "sub": f"••••{a['last4']} {a['currency']}", "link": f"/accounts/{a['id']}"} for a in r["items"]]
    if ctx.has("payees.view"):
        rows = (await db.scalars(select(Payee).where(Payee.company_id.in_(ctx.company_ids), Payee.status != "deleted", Payee.name.ilike(f"%{q}%")).order_by(Payee.name).limit(5))).all()
        out["payees"] = [{"id": p.id, "label": p.name, "sub": p.country, "link": f"/payees/{p.id}"} for p in rows]
    if ctx.has("payments.view"):
        rows = (await db.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status != "DELETED", or_(Payment.reference.ilike(f"{q}%"), Payment.payee_name.ilike(f"%{q}%"))).order_by(Payment.created_at.desc()).limit(5))).all()
        out["payments"] = [{"id": p.id, "label": p.reference, "sub": f"{p.payee_name} {p.amount:,.2f} {p.currency}", "link": f"/payments/{p.id}"} for p in rows]
    if ctx.has("transactions.view"):
        try:
            r = await tsvc.search(db, ctx, {"filters": {"q": q}, "limit": 5})
            out["transactions"] = [{"id": t["id"], "label": t["description"], "sub": f"{t['posted_date']} {t['amount']} {t['currency']}", "link": f"/transactions/{t['id']}"} for t in r["items"]]
        except Exception:  # noqa: BLE001  (a query like '***' is not searchable text)
            out["transactions"] = []
    rows = (await db.scalars(select(HelpArticle).where(HelpArticle.status == "published", HelpArticle.kind != "glossary", HelpArticle.title.ilike(f"%{q}%")).limit(5))).all()
    out["help"] = [{"id": h.slug, "label": h.title, "sub": h.kind, "link": f"/help/{h.slug}"} for h in rows]
    return out


@router.get("/meta/now")
async def now(ctx: Ctx = Depends(authenticated())):
    n = clock.now()
    return {"utc": n.isoformat(), "bank_time": clock.bank_now().isoformat(), "business_date": clock.today().isoformat(),
            "release": settings.release_version, "bank_tz": settings.bank_tz}


@router.get("/calendars")
async def list_calendars(ctx: Ctx = Depends(authenticated())):
    return {"items": [{"code": c, **v} for c, v in calendars.calendars.items()]}


@router.get("/calendars/{code}/holidays")
async def holidays(code: str, year: int | None = None, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    from app.models.platform import Holiday

    stmt = select(Holiday).where(Holiday.calendar_code == code)
    if year:
        stmt = stmt.where(Holiday.date.like(f"{year}-%"))
    rows = (await db.scalars(stmt.order_by(Holiday.date))).all()
    return {"items": [{"date": h.date, "name": h.name} for h in rows]}


@router.get("/cutoffs")
async def cutoffs(ctx: Ctx = Depends(authenticated())):
    rails = ["book", "ach_same_day", "ach", "wire_domestic", "wire_intl", "instant", "check", "positive_pay_decision"]
    out = []
    for r in rails:
        st = calendars.cutoff_status(r)
        info = calendars.cutoff_for(r)
        out.append({**st, "label": info.label if info else st.get("label"), "time": info.time if info else None})
    return {"items": out}


@router.post("/calendars/effective-date")
async def effective_date(body: dict, ctx: Ctx = Depends(authenticated())):
    from datetime import date

    return calendars.effective_date_for(body["rail"], date.fromisoformat(body["requested_date"]), product=body.get("product", "*"),
                                        currency=body.get("currency", "USD"))


@router.get("/bank-directory/lookup")
async def bank_lookup(aba: str | None = None, bic: str | None = None, iban: str | None = None, q: str | None = None,
                      ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    from app.formats.validators import aba_valid, iban_valid

    stmt = select(BankDirectory)
    result: dict = {}
    if aba:
        stmt = stmt.where(BankDirectory.identifier == aba, BankDirectory.type == "aba")
        result["aba_valid"] = aba_valid(aba)
    elif bic:
        stmt = stmt.where(BankDirectory.identifier.like(f"{bic.upper()[:8]}%"), BankDirectory.type == "bic")
    elif iban:
        result["iban_valid"] = iban_valid(iban)
        stmt = stmt.where(BankDirectory.type == "bic", BankDirectory.country == iban[:2].upper())
    elif q:
        stmt = stmt.where(BankDirectory.name.ilike(f"%{q}%"))
    rows = (await db.scalars(stmt.limit(25))).all()
    result["items"] = [{"identifier": b.identifier, "type": b.type, "name": b.name, "address": b.address, "city": b.city, "country": b.country,
                        "ach": b.ach_participant, "wire": b.wire_participant, "rtp": b.rtp_participant, "fednow": b.fednow_participant} for b in rows]
    return result
