"""Accounts endpoints (SPEC 9.1 ACCOUNTS): overview, detail, balances, history, views, groups, books, refresh, letters."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core import security
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.dates import DateSpec, resolve
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.accounts import service as svc
from app.entitlements import service as ents
from app.formats.pdf import Doc, signature
from app.models.accounts import (Account, AccountBalance, AccountGroup, AccountGroupMember, AccountNickname, BalanceSnapshot, Book, BookAccount, Statement,
                                 Transaction)
from app.models.entitlements import Role, UserGrant, UserRole
from app.models.identity import Company, LegalEntity, User
from app.models.ops import PPException, SweepExecution
from app.simulators import core_banking

router = APIRouter(tags=["accounts"])


class AccountSearch(BaseModel):
    filters: dict = {}
    sort_by: str = "nickname"
    sort_dir: str = "asc"
    group_by: str | None = None
    limit: int = 200
    offset: int = 0
    balance_columns: list[str] | None = None
    include_items: bool = True


@router.post("/accounts/search")
async def search_accounts(body: AccountSearch, ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Server-side search, sort, filter and grouping for 1,000+ accounts (ACCT-01, ACCT-02)."""
    return await svc.search(db, ctx, body.model_dump())


@router.get("/accounts")
async def list_accounts(q: str | None = None, account_type: str | None = None, currency: str | None = None, status: str | None = None, group_by: str | None = None,
                        limit: int = Query(200, le=2000), offset: int = 0, ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    f: dict = {}
    if q:
        f["q"] = q
    if account_type:
        f["account_types"] = [account_type]
    if currency:
        f["currencies"] = [currency]
    if status:
        f["statuses"] = [status]
    return await svc.search(db, ctx, {"filters": f, "group_by": group_by, "limit": limit, "offset": offset})


@router.get("/accounts/picker")
async def account_picker(q: str | None = None, perm: str = "accounts.view", currency: str | None = None, limit: int = Query(50, le=200),
                         ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Searchable account picker grouped by legal entity, showing available balance. `perm` limits to accounts the user can act on."""
    f: dict = {"statuses": ["open"], "q": q} if q else {"statuses": ["open"]}
    if currency:
        f["currencies"] = [currency]
    if perm != "accounts.view":
        f["authority"] = {"transfers.initiate": "transfer", "payments.initiate": "pay", "pospay.decision": "decision"}.get(perm, "view")
    stmt = svc.base_query(ctx, f).where(Account.account_type != "credit", Account.is_external.is_(False)).order_by(LegalEntity.name, Account.nickname).limit(limit)
    rows = (await db.execute(stmt)).all()
    return {"items": [{"id": a.id, "label": a.nickname or a.account_subtype, "last4": a.account_number_last4, "currency": a.currency, "legal_entity": le,
                       "legal_entity_id": a.legal_entity_id, "available": svc.money_str(b.current_available) if b else None, "subtype": a.account_subtype} for a, b, le in rows]}


# ----------------------------------------------------- derived views (ACCT-18) -------------------------------------------------
@router.get("/accounts/views/tree")
async def tree_view(ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """company -> legal entity -> master -> sub-accounts."""
    rows = (await db.execute(svc.base_query(ctx, {}).order_by(Account.nickname))).all()
    companies = {c.id: c.name for c in (await db.scalars(select(Company).where(Company.id.in_(ctx.company_ids)))).all()}
    subs: dict[str, list] = {}
    items = {}
    for a, b, le in rows:
        d = svc.account_dict(a, b, le, columns=["current_ledger", "current_available"])
        items[a.id] = (a, d)
        if a.parent_account_id:
            subs.setdefault(a.parent_account_id, []).append(d)
    tree: dict = {}
    for aid, (a, d) in items.items():
        if a.parent_account_id and a.parent_account_id in items:
            continue
        co = tree.setdefault(a.company_id, {"id": a.company_id, "name": companies.get(a.company_id), "entities": {}})
        ent = co["entities"].setdefault(a.legal_entity_id, {"id": a.legal_entity_id, "name": d["legal_entity"], "accounts": []})
        ent["accounts"].append({**d, "children": subs.get(aid, [])})
    return {"companies": [{**c, "entities": list(c["entities"].values())} for c in tree.values()]}


@router.get("/accounts/views/currency-summary")
async def currency_summary(ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await svc.totals(db, ctx, {})


@router.post("/accounts/views/balance-matrix")
async def balance_matrix(body: AccountSearch, days: int = Query(10, ge=2, le=40), ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Accounts as rows, last N business days as columns (closing ledger)."""
    dates: list[date] = []
    cur = clock.today()
    while len(dates) < days:
        cur = calendars.prev_business_day("USD-FED", cur)
        dates.append(cur)
    dates.reverse()
    rows = (await db.execute(svc.base_query(ctx, body.filters).order_by(Account.nickname).limit(min(body.limit, 1500)).offset(body.offset))).all()
    ids = [r[0].id for r in rows]
    snaps = (await db.scalars(select(BalanceSnapshot).where(BalanceSnapshot.account_id.in_(ids), BalanceSnapshot.balance_type_code == "015",
                                                           BalanceSnapshot.as_of.in_([d.isoformat() for d in dates])))).all() if ids else []
    m: dict[str, dict[str, str]] = {}
    for sn in snaps:
        m.setdefault(sn.account_id, {})[sn.as_of] = svc.money_str(sn.amount)
    return {"dates": [d.isoformat() for d in dates], "items": [{**svc.account_dict(a, b, le, columns=["current_ledger"]),
                                                               "series": [m.get(a.id, {}).get(d.isoformat()) for d in dates]} for a, b, le in rows]}


@router.post("/accounts/views/day-compare")
async def day_compare(body: AccountSearch, ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Current day vs prior day side by side (ACCT-05/18)."""
    rows = (await db.execute(svc.base_query(ctx, body.filters).order_by(Account.nickname).limit(min(body.limit, 1500)).offset(body.offset))).all()
    out = []
    for a, b, le in rows:
        if b is None:
            continue
        out.append({**svc.account_dict(a, b, le, columns=["current_ledger", "current_available", "closing_ledger", "closing_available"]),
                    "delta_ledger": svc.money_str(b.current_ledger - b.closing_ledger), "prior_day_date": b.prior_day_date})
    return {"items": out}


@router.post("/accounts/views/exceptions")
async def exceptions_view(body: AccountSearch, ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Overdrawn, below target, frozen, positive pay exceptions pending."""
    rows = (await db.execute(svc.base_query(ctx, body.filters).where(Account.status != "closed"))).all()
    pp = dict((await db.execute(select(PPException.account_id, func.count()).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open")
                                .group_by(PPException.account_id))).all())
    out = []
    for a, b, le in rows:
        reasons = []
        if b and a.account_type != "credit" and b.current_available < 0:
            reasons.append("overdrawn")
        if b and a.target_balance is not None and b.current_ledger < a.target_balance:
            reasons.append("below_target")
        if a.status == "frozen":
            reasons.append("frozen")
        if pp.get(a.id):
            reasons.append("positive_pay_pending")
        if reasons:
            out.append({**svc.account_dict(a, b, le, columns=["current_ledger", "current_available"]), "reasons": reasons, "pospay_open": pp.get(a.id, 0)})
    return {"items": out, "total": len(out)}


@router.get("/accounts/views/structure-map")
async def structure_map(ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Sweep / ZBA hierarchy as a tree with amounts on the links (latest sweep execution)."""
    rows = (await db.execute(svc.base_query(ctx, {}).where(Account.account_subtype.in_(("zba_master", "zba_sub", "target_balance_sub", "concentration_master", "cda_funding", "cda"))))).all()
    by_id = {a.id: (a, b, le) for a, b, le in rows}
    latest = {}
    for e in (await db.scalars(select(SweepExecution).where(SweepExecution.company_id.in_(ctx.company_ids)).order_by(SweepExecution.business_date.desc()).limit(3000))).all():
        latest.setdefault((e.from_account_id, e.to_account_id), e)
    nodes, links = [], []
    for aid, (a, b, le) in by_id.items():
        nodes.append({**svc.account_dict(a, b, le, columns=["current_ledger", "current_available"])})
        if a.parent_account_id and a.parent_account_id in by_id:
            e = latest.get((a.id, a.parent_account_id)) or latest.get((a.parent_account_id, a.id))
            links.append({"from": a.parent_account_id, "to": a.id, "last_amount": svc.money_str(e.amount) if e else None, "business_date": e.business_date if e else None,
                          "direction": "to_master" if e and e.to_account_id == a.parent_account_id else "from_master" if e else None})
    return {"nodes": nodes, "links": links}


@router.get("/accounts/sparklines")
async def sparklines(ids: str, days: int = Query(30, le=120), ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    id_list = [i for i in ids.split(",") if i][:200]
    allowed = (await db.scalars(select(Account.id).where(Account.id.in_(id_list), Account.company_id.in_(ctx.company_ids)))).all()
    since = (clock.today() - timedelta(days=int(days * 1.5))).isoformat()
    rows = (await db.scalars(select(BalanceSnapshot).where(BalanceSnapshot.account_id.in_(allowed), BalanceSnapshot.balance_type_code == "015",
                                                           BalanceSnapshot.as_of >= since).order_by(BalanceSnapshot.as_of))).all()
    out: dict[str, list[float]] = {a: [] for a in allowed}
    for r in rows:
        out[r.account_id].append(float(r.amount))
    return {"series": {k: v[-days:] for k, v in out.items()}}


# ----------------------------------------------------- refresh (ACCT-06) ----------------------------------------------------------
class RefreshIn(BaseModel):
    account_ids: list[str] | None = None


@router.post("/accounts/refresh")
async def refresh(body: RefreshIn, ctx: Ctx = Depends(require("accounts.refresh")), db: AsyncSession = Depends(get_db, scope="function")):
    if body.account_ids:
        ok = (await db.scalars(select(Account.id).where(Account.id.in_(body.account_ids), Account.company_id.in_(ctx.company_ids)))).all()
        res = await core_banking.refresh(db, ok)
    else:
        res = await core_banking.refresh(db, None, ctx.company_ids, generate=False)
    return {"refreshed": len(res), "items": res[:200], "source": "core", "at": clock.now().isoformat()}


# ----------------------------------------------------- groups & books -----------------------------------------------------------
class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    shared: bool = True
    description: str | None = None
    account_ids: list[str] = []


@router.get("/account-groups")
async def groups(ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(AccountGroup).where(AccountGroup.company_id.in_(ctx.company_ids)).order_by(AccountGroup.name))).all()
    cnt = dict((await db.execute(select(AccountGroupMember.group_id, func.count()).group_by(AccountGroupMember.group_id))).all())
    return {"items": [{**to_dict(g), "count": cnt.get(g.id, 0)} for g in rows if g.shared or g.owner_user_id == ctx.user_id]}


@router.post("/account-groups")
async def create_group(body: GroupIn, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = AccountGroup(id=uuid7(), company_id=ctx.company_id, owner_user_id=ctx.user_id, name=body.name, shared=body.shared, description=body.description, created_by=ctx.user_id)
    db.add(g)
    await db.flush()
    ids = (await db.scalars(select(Account.id).where(Account.id.in_(body.account_ids), Account.company_id.in_(ctx.company_ids)))).all()
    for aid in ids:
        db.add(AccountGroupMember(group_id=g.id, account_id=aid))
    await audit(db, ctx, "account_group.created", "account_group", g.id, after={"name": body.name, "members": len(ids)})
    return to_dict(g)


@router.patch("/account-groups/{group_id}")
async def update_group(group_id: str, body: GroupIn, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, AccountGroup, group_id)
    g.name, g.shared, g.description = body.name, body.shared, body.description
    return to_dict(g)


@router.delete("/account-groups/{group_id}")
async def delete_group(group_id: str, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, AccountGroup, group_id)
    await db.execute(delete(AccountGroupMember).where(AccountGroupMember.group_id == g.id))
    await db.delete(g)
    await audit(db, ctx, "account_group.deleted", "account_group", group_id)
    return {"ok": True}


class MembersIn(BaseModel):
    account_ids: list[str]


@router.post("/account-groups/{group_id}/members")
async def add_members(group_id: str, body: MembersIn, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    """'Add to group' row shortcut (ACCT-07): an account may be in several groups (ACCT-09)."""
    g = await get_scoped(db, ctx, AccountGroup, group_id)
    ids = (await db.scalars(select(Account.id).where(Account.id.in_(body.account_ids), Account.company_id.in_(ctx.company_ids)))).all()
    have = set((await db.scalars(select(AccountGroupMember.account_id).where(AccountGroupMember.group_id == g.id))).all())
    for aid in ids:
        if aid not in have:
            db.add(AccountGroupMember(group_id=g.id, account_id=aid))
    return {"added": len([i for i in ids if i not in have])}


@router.delete("/account-groups/{group_id}/members/{account_id}")
async def remove_member(group_id: str, account_id: str, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    g = await get_scoped(db, ctx, AccountGroup, group_id)
    await db.execute(delete(AccountGroupMember).where(AccountGroupMember.group_id == g.id, AccountGroupMember.account_id == account_id))
    return {"ok": True}


class BookIn(BaseModel):
    name: str
    base_currency: str = "USD"
    account_ids: list[str] = []
    access_user_ids: list[str] = []


@router.get("/books")
async def books(ctx: Ctx = Depends(require("accounts.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Book).where(Book.company_id.in_(ctx.company_ids)).order_by(Book.name))).all()
    cnt = dict((await db.execute(select(BookAccount.book_id, func.count()).group_by(BookAccount.book_id))).all())
    return {"items": [{**to_dict(b), "count": cnt.get(b.id, 0)} for b in rows if not b.access_user_ids or ctx.user_id in b.access_user_ids or ctx.has("admin.settings.view")]}


@router.post("/books")
async def create_book(body: BookIn, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    b = Book(id=uuid7(), company_id=ctx.company_id, name=body.name, base_currency=body.base_currency, access_user_ids=body.access_user_ids, created_by=ctx.user_id)
    db.add(b)
    await db.flush()
    for aid in (await db.scalars(select(Account.id).where(Account.id.in_(body.account_ids), Account.company_id.in_(ctx.company_ids)))).all():
        db.add(BookAccount(book_id=b.id, account_id=aid))
    await audit(db, ctx, "book.created", "book", b.id, after={"name": body.name})
    return to_dict(b)


@router.put("/books/{book_id}")
async def update_book(book_id: str, body: BookIn, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, Book, book_id)
    b.name, b.base_currency, b.access_user_ids = body.name, body.base_currency, body.access_user_ids
    await db.execute(delete(BookAccount).where(BookAccount.book_id == b.id))
    for aid in (await db.scalars(select(Account.id).where(Account.id.in_(body.account_ids), Account.company_id.in_(ctx.company_ids)))).all():
        db.add(BookAccount(book_id=b.id, account_id=aid))
    return to_dict(b)


@router.delete("/books/{book_id}")
async def delete_book(book_id: str, ctx: Ctx = Depends(require("accounts.manage")), db: AsyncSession = Depends(get_db, scope="function")):
    b = await get_scoped(db, ctx, Book, book_id)
    await db.execute(delete(BookAccount).where(BookAccount.book_id == b.id))
    await db.delete(b)
    return {"ok": True}


# ----------------------------------------------------- account detail -------------------------------------------------------------
@router.get("/accounts/{account_id}")
async def account_detail(account_id: str, ctx: Ctx = Depends(require("accounts.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    a, b, le = await svc.get_account(db, ctx, account_id)
    nicks = await svc.nickname_map(db, ctx, [a.id])
    d = svc.account_dict(a, b, le, nicks.get(a.id))
    pp_open = await db.scalar(select(func.count()).select_from(PPException).where(PPException.account_id == a.id, PPException.status == "open"))
    d["pospay_open"] = pp_open or 0
    d["permissions"] = {"transfer_from": ents.can_on_account(ctx.ent, "transfers.internal.initiate", a.id), "pay_from": ents.can_on_account(ctx.ent, "payments.wire.initiate", a.id) or
                        ents.can_on_account(ctx.ent, "payments.ach.initiate", a.id), "decision": ents.can_on_account(ctx.ent, "pospay.decision", a.id) and "positive_pay" in (a.services_json or []),
                        "stop_payment": ctx.has("stop.initiate") and a.account_type in ("demand_deposit", "structured"), "reveal": ctx.has("accounts.reveal_number")}
    return d


@router.get("/accounts/{account_id}/balances")
async def account_balances(account_id: str, ctx: Ctx = Depends(require("accounts.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    a, b, _ = await svc.get_account(db, ctx, account_id)
    items = []
    for key, label, code, desc in R.BALANCE_TYPES:
        items.append({"key": key, "label": label, "bai_code": code, "description": desc, "amount": svc.money_str(getattr(b, key)) if b else None, "currency": a.currency})
    return {"items": items, "as_of": b.as_of.isoformat() if b else None, "base_current_ledger": svc.money_str(b.base_current_ledger) if b else None,
            "source": b.source if b else None}


@router.get("/accounts/{account_id}/balance-history")
async def balance_history(account_id: str, preset: str | None = "last_90_days", date_from: str | None = None, date_to: str | None = None, granularity: str = "daily",
                          type_code: str = "015", ctx: Ctx = Depends(require("accounts.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    """ACCT-13: up to 7 years, daily granularity; chart and table."""
    a, _, _ = await svc.get_account(db, ctx, account_id)
    lo, hi = resolve(DateSpec(preset=None if date_from else preset, from_date=date_from, to_date=date_to), int(ctx.setting("fiscal_year_start_month", 1)))
    stmt = select(BalanceSnapshot).where(BalanceSnapshot.account_id == a.id, BalanceSnapshot.balance_type_code == type_code)
    if lo:
        stmt = stmt.where(BalanceSnapshot.as_of >= lo.isoformat())
    if hi:
        stmt = stmt.where(BalanceSnapshot.as_of <= hi.isoformat())
    rows = (await db.scalars(stmt.order_by(BalanceSnapshot.as_of))).all()
    pts = [{"date": r.as_of, "amount": svc.money_str(r.amount)} for r in rows]
    if granularity == "monthly":
        last: dict[str, dict] = {}
        for p in pts:
            last[p["date"][:7]] = p
        pts = list(last.values())
    return {"currency": a.currency, "from": lo.isoformat() if lo else None, "to": hi.isoformat() if hi else None, "granularity": granularity, "points": pts, "count": len(pts)}


@router.get("/accounts/{account_id}/day-report")
async def day_report(account_id: str, mode: str = Query("current", pattern="^(current|prior)$"), ctx: Ctx = Depends(require("accounts.view", account_param="account_id")),
                     db: AsyncSession = Depends(get_db, scope="function")):
    """ACCT-05: current-day (intraday, latest balances with as-of) vs prior-day (final balances, all posted items)."""
    a, b, _ = await svc.get_account(db, ctx, account_id)
    day = clock.today() if mode == "current" else calendars.prev_business_day("USD-FED", clock.today())
    ctx.need("transactions.view", a.id)
    stmt = select(Transaction).where(Transaction.account_id == a.id, Transaction.posted_date == day.isoformat())
    if mode == "prior":
        stmt = stmt.where(Transaction.status.in_(("posted", "float", "returned")))
    rows = (await db.scalars(stmt.order_by(Transaction.posted_at.desc(), Transaction.id.desc()).limit(1000))).all()
    return {"mode": mode, "business_date": day.isoformat(), "as_of": (b.as_of.isoformat() if b and mode == "current" else f"{day.isoformat()}T23:59:59Z"),
            "opening_ledger": svc.money_str(b.opening_ledger) if b else None, "closing_ledger": svc.money_str(b.closing_ledger) if b else None,
            "current_ledger": svc.money_str(b.current_ledger) if b else None, "current_available": svc.money_str(b.current_available) if b else None,
            "transactions": [to_dict(t, include=["id", "posted_date", "posted_at", "status", "dc", "amount", "currency", "description", "bai_type_code", "rail", "counterparty_name"]) for t in rows],
            "count": len(rows)}


class NickIn(BaseModel):
    nickname: str = Field(max_length=80)
    scope: str = "user"


@router.patch("/accounts/{account_id}/nickname")
async def set_nickname(account_id: str, body: NickIn, ctx: Ctx = Depends(require("accounts.view", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    a, _, _ = await svc.get_account(db, ctx, account_id)
    if body.scope == "company":
        ctx.need("accounts.manage")
        a.nickname = body.nickname
        await audit(db, ctx, "account.renamed", "account", a.id, after={"nickname": body.nickname})
    else:
        row = await db.get(AccountNickname, (a.id, ctx.user_id))
        if row:
            row.nickname = body.nickname
        else:
            db.add(AccountNickname(account_id=a.id, user_id=ctx.user_id, nickname=body.nickname))
    return {"ok": True}


@router.post("/accounts/{account_id}/reveal-number")
async def reveal_number(account_id: str, ctx: Ctx = Depends(require("accounts.reveal_number", account_param="account_id")), db: AsyncSession = Depends(get_db, scope="function")):
    """ACCT-12: masked by default; reveal the full number with entitlement, audited."""
    a, _, _ = await svc.get_account(db, ctx, account_id)
    await audit(db, ctx, "account.number_revealed", "account", a.id)
    return {"account_number": security.decrypt(a.account_number_enc) if a.account_number_enc else None, "iban": a.iban, "routing_number": a.routing_number, "bic": a.bic}


@router.get("/accounts/{account_id}/users")
async def account_users(account_id: str, ctx: Ctx = Depends(require("admin.users.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """ACCT-08 users tab: who has authority on this account (view / transfer from / pay from / decision)."""
    a, _, _ = await svc.get_account(db, ctx, account_id)
    users = (await db.scalars(select(User).where(User.company_id.in_(ctx.company_ids), User.status == "active"))).all()
    out = []
    for u in users:
        ent = await ents.load(db, u)
        row = {"id": u.id, "login_id": u.login_id, "display_name": u.display_name,
               "view": ents.can_on_account(ent, "accounts.view", a.id),
               "transfer_from": ents.can_on_account(ent, "transfers.internal.initiate", a.id),
               "pay_from": ents.can_on_account(ent, "payments.wire.initiate", a.id) or ents.can_on_account(ent, "payments.ach.initiate", a.id),
               "decision": ents.can_on_account(ent, "pospay.decision", a.id)}
        if any(row[k] for k in ("view", "transfer_from", "pay_from", "decision")):
            out.append(row)
    return {"items": out}


@router.get("/accounts/{account_id}/statements")
async def account_statements(account_id: str, limit: int = Query(120, le=200), ctx: Ctx = Depends(require("statements.view", account_param="account_id")),
                             db: AsyncSession = Depends(get_db, scope="function")):
    a, _, _ = await svc.get_account(db, ctx, account_id, "statements.view")
    rows = (await db.scalars(select(Statement).where(Statement.account_id == a.id).order_by(Statement.period_end.desc()).limit(limit))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.get("/accounts/{account_id}/verification-letter")
async def verification_letter(account_id: str, counterparty: str | None = None, ctx: Ctx = Depends(require("accounts.letter", account_param="account_id")),
                              db: AsyncSession = Depends(get_db, scope="function")):
    """ACCT-14: signed PDF with account and routing number for sharing with a counterparty."""
    a, _, le = await svc.get_account(db, ctx, account_id, "accounts.letter")
    company = await db.get(Company, a.company_id)
    number = security.decrypt(a.account_number_enc) if a.account_number_enc else "n/a"
    doc = Doc("Account verification letter", subtitle=f"Issued {clock.today().isoformat()}")
    doc.para(f"To whom it may concern{' at ' + counterparty if counterparty else ''},")
    doc.para(f"Demo Bank confirms that the account below is held in the name of {le} ({company.name}) and is {a.status}.")
    rows = [("Account holder", le), ("Account type", svc.SUBTYPE_LABEL.get(a.account_subtype, a.account_subtype)), ("Account number", number), ("Currency", a.currency),
            ("Opened", a.opened_at or "-")]
    if a.routing_number:
        rows.insert(3, ("ABA routing number (ACH and wire)", a.routing_number))
    if a.bic:
        rows.append(("SWIFT / BIC", a.bic))
    if a.iban:
        rows.append(("IBAN", a.iban))
    doc.kv(rows)
    code = signature(f"{a.id}|{number}|{clock.today()}")
    doc.h2("Digital signature")
    doc.para(f"This letter was generated electronically by Demo Bank and does not need a handwritten signature. Verification code: {code}. "
             "The bank can confirm this code on request. This is a prototype document with fictional data.")
    await audit(db, ctx, "account.letter_generated", "account", a.id, after={"counterparty": counterparty})
    return Response(doc.output_bytes(), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="account-letter-{a.account_number_last4}.pdf"'})


_ = (Decimal, Role, UserGrant, UserRole)
