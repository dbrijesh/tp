"""Accounts and information reporting (ACCT-01..19): filtering, grouping, aggregation in base currency."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, Select, and_, func, or_, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core import security
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import from_minor
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, AccountGroup, AccountGroupMember, AccountNickname, Book, BookAccount
from app.models.identity import Company, LegalEntity
from app.models.ops import PPException

SUBTYPE_LABEL = {sub: lab for _, sub, lab in R.ACCOUNT_TYPES}
BAL_COLS = [k for k, *_ in R.BALANCE_TYPES]
SORTABLE = {"nickname": Account.nickname, "account_subtype": Account.account_subtype, "currency": Account.currency, "status": Account.status,
            "bank_name": Account.bank_name, "country": Account.country, "opened_at": Account.opened_at, "last_activity_date": Account.last_activity_date,
            "account_number": Account.account_number_last4, "legal_entity": LegalEntity.name, "role": Account.role, "interest_rate": Account.interest_rate,
            "source": Account.source_format, **{c: getattr(AccountBalance, c) for c in BAL_COLS}, "base_current_ledger": AccountBalance.base_current_ledger,
            "base_current_available": AccountBalance.base_current_available}


def base_query(ctx: Ctx, f: dict | None = None) -> Select:
    f = f or {}
    stmt = (select(Account, AccountBalance, LegalEntity.name)
            .join(AccountBalance, AccountBalance.account_id == Account.id, isouter=True)
            .join(LegalEntity, LegalEntity.id == Account.legal_entity_id)
            .where(Account.company_id.in_(ctx.company_ids)))
    allowed = ents.allowed_accounts(ctx.ent, "accounts.view")
    if allowed is not None:
        stmt = stmt.where(Account.id.in_(allowed))
    return apply_filters(stmt, f, ctx)


def apply_filters(stmt: Select, f: dict, ctx: Ctx) -> Select:  # noqa: C901
    """ACCT-17: every attribute filter is combinable."""
    w = []
    if f.get("account_types"):
        w.append(Account.account_type.in_(f["account_types"]))
    if f.get("account_subtypes"):
        w.append(Account.account_subtype.in_(f["account_subtypes"]))
    if f.get("legal_entity_ids"):
        w.append(Account.legal_entity_id.in_(f["legal_entity_ids"]))
    if f.get("company_ids"):
        w.append(Account.company_id.in_([c for c in f["company_ids"] if c in ctx.company_ids]))
    if f.get("account_ids"):
        w.append(Account.id.in_(f["account_ids"]))
    if f.get("group_ids"):
        w.append(Account.id.in_(select(AccountGroupMember.account_id).where(AccountGroupMember.group_id.in_(f["group_ids"]))))
    if f.get("book_ids"):
        w.append(Account.id.in_(select(BookAccount.account_id).where(BookAccount.book_id.in_(f["book_ids"]))))
    if f.get("banks"):
        w.append(Account.bank_name.in_(f["banks"]))
    if f.get("currencies"):
        w.append(Account.currency.in_(f["currencies"]))
    if f.get("countries"):
        w.append(Account.country.in_(f["countries"]))
    if f.get("statuses"):
        w.append(Account.status.in_(f["statuses"]))
    if f.get("roles"):
        w.append(Account.role.in_(f["roles"]))
    if f.get("services"):
        mode = f.get("services_mode", "any")
        conds = [func.json_extract(Account.services_json, "$").like(f'%"{s}"%') for s in f["services"]]
        w.append(and_(*conds) if mode == "all" else or_(*conds))
    if f.get("tags"):
        w.append(or_(*[func.json_extract(Account.tags_json, "$").like(f'%"{t}"%') for t in f["tags"]]))
    if f.get("overdrawn") is True:
        w.append(AccountBalance.current_available < 0)
        w.append(Account.account_type != "credit")
    elif f.get("overdrawn") is False:
        w.append(AccountBalance.current_available >= 0)
    if f.get("below_target") is True:
        w.append(and_(Account.target_balance.is_not(None), AccountBalance.current_ledger < Account.target_balance))
    if f.get("above_target") is True:
        w.append(and_(Account.target_balance.is_not(None), AccountBalance.current_ledger > Account.target_balance))
    if f.get("interest_bearing") is not None:
        w.append(Account.interest_bearing.is_(bool(f["interest_bearing"])))
    for key, col in (("opened", Account.opened_at), ("last_activity", Account.last_activity_date)):
        v = f.get(key)
        if v:
            if v.get("from"):
                w.append(col >= v["from"])
            if v.get("to"):
                w.append(col <= v["to"])
    if f.get("authority"):
        perm = {"view": "accounts.view", "transfer": "transfers.initiate", "pay": "payments.initiate", "decision": "pospay.decision"}[f["authority"]]
        allowed = ents.allowed_accounts(ctx.ent, perm)
        prefix = {"transfers.initiate": "transfers.", "payments.initiate": "payments."}.get(perm)
        holds = any(p.startswith(prefix) and p.endswith(".initiate") for p in ctx.ent.perms) if prefix else ctx.ent.has(perm)
        if not holds:
            w.append(Account.id == "none")
        elif allowed is not None:
            w.append(Account.id.in_(allowed))
    for col, rng_ in (f.get("balance_ranges") or {}).items():
        if col not in BAL_COLS:
            raise AppError("VALIDATION_ERROR", f"Unknown balance column {col}")
        c = getattr(AccountBalance, col)
        if rng_.get("min") not in (None, ""):
            w.append(c >= Decimal(str(rng_["min"])))
        if rng_.get("max") not in (None, ""):
            w.append(c <= Decimal(str(rng_["max"])))
    q = (f.get("q") or "").strip()
    if q:
        if q.isdigit() and len(q) > 4:
            w.append(Account.account_number_last4 == q[-4:])  # refined to a full-number match in Python (entitled users only)
        else:
            like = f"%{q}%"
            w.append(or_(Account.nickname.ilike(like), Account.account_number_last4 == q[-4:] if q.isdigit() else Account.nickname.ilike(like), LegalEntity.name.ilike(like),
                         Account.account_subtype.ilike(like.replace(" ", "_")), Account.bank_name.ilike(like)))
    if w:
        stmt = stmt.where(and_(*w))
    return stmt


def full_number_match(q: str, a: Account, ctx: Ctx) -> bool:
    if not (q.isdigit() and len(q) > 4):
        return True
    if not ctx.has("accounts.reveal_number") or not a.account_number_enc:
        return a.account_number_last4 == q[-4:]
    return security.decrypt(a.account_number_enc) == q


def money_str(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


def account_dict(a: Account, bal: AccountBalance | None, le_name: str | None, nick: str | None = None, columns: list[str] | None = None) -> dict:
    cols = columns or BAL_COLS
    d: dict[str, Any] = {
        "id": a.id, "company_id": a.company_id, "legal_entity_id": a.legal_entity_id, "legal_entity": le_name, "nickname": nick or a.nickname, "company_nickname": a.nickname,
        "number_masked": security.mask_account(a.account_number_last4), "last4": a.account_number_last4, "bank_name": a.bank_name, "is_external": a.is_external,
        "routing_number": a.routing_number, "bic": a.bic, "iban_masked": f"{a.iban[:4]}••••{a.iban[-4:]}" if a.iban else None, "account_type": a.account_type,
        "account_subtype": a.account_subtype, "subtype_label": SUBTYPE_LABEL.get(a.account_subtype, a.account_subtype), "role": a.role, "currency": a.currency,
        "country": a.country, "status": a.status, "opened_at": a.opened_at, "last_activity_date": a.last_activity_date, "interest_rate": money_str(a.interest_rate),
        "interest_bearing": a.interest_bearing, "overdraft_limit": money_str(a.overdraft_limit), "target_balance": money_str(a.target_balance), "parent_account_id": a.parent_account_id,
        "cda": a.cda_flag, "services": a.services_json or [], "tags": a.tags_json or [], "branch": a.branch, "source": bal.source if bal else a.source_format,
        "last_refreshed_at": a.last_refreshed_at.isoformat() if a.last_refreshed_at else None, "as_of": bal.as_of.isoformat() if bal and bal.as_of else None,
    }
    if bal:
        d["balances"] = {c: money_str(getattr(bal, c)) for c in cols}
        d["base_current_ledger"] = money_str(bal.base_current_ledger)
        d["base_current_available"] = money_str(bal.base_current_available)
        d["overdrawn"] = bal.current_available < 0 and a.account_type != "credit"
        d["below_target"] = a.target_balance is not None and bal.current_ledger < a.target_balance
        d["prior_day_date"] = bal.prior_day_date
    return d


async def nickname_map(s: AsyncSession, ctx: Ctx, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = (await s.scalars(select(AccountNickname).where(AccountNickname.user_id == ctx.user_id, AccountNickname.account_id.in_(ids)))).all()
    return {r.account_id: r.nickname for r in rows}


async def totals(s: AsyncSession, ctx: Ctx, f: dict) -> dict:
    """Server-side totals over the whole filtered set, in base currency and by currency (ACCT-02)."""
    sub = base_query(ctx, f).with_only_columns(Account.id, Account.currency, AccountBalance.current_ledger, AccountBalance.current_available,
                                               AccountBalance.base_current_ledger, AccountBalance.base_current_available).subquery()
    q = select(sub.c.currency, func.count(), func.sum(type_coerce(sub.c.current_ledger, BigInteger)), func.sum(type_coerce(sub.c.current_available, BigInteger)),
               func.sum(type_coerce(sub.c.base_current_ledger, BigInteger)), func.sum(type_coerce(sub.c.base_current_available, BigInteger))).group_by(sub.c.currency)
    by_ccy = []
    tl = ta = Decimal(0)
    n = 0
    for ccy, cnt, led, av, bl, ba in (await s.execute(q)).all():
        by_ccy.append({"currency": ccy, "count": cnt, "current_ledger": money_str(from_minor(led)), "current_available": money_str(from_minor(av)),
                       "base_current_ledger": money_str(from_minor(bl)), "base_current_available": money_str(from_minor(ba))})
        tl += from_minor(bl) or 0
        ta += from_minor(ba) or 0
        n += cnt
    by_ccy.sort(key=lambda r: -abs(Decimal(r["base_current_ledger"] or 0)))
    return {"count": n, "base_currency": "USD", "base_current_ledger": money_str(tl), "base_current_available": money_str(ta), "by_currency": by_ccy}


async def search(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    f = body.get("filters") or {}
    limit = min(int(body.get("limit", 200)), 2000)
    off = int(body.get("offset", 0))
    sort_key = body.get("sort_by") or "nickname"
    desc = (body.get("sort_dir") or "asc") == "desc"
    stmt = base_query(ctx, f)
    col = SORTABLE.get(sort_key)
    if col is None:
        raise AppError("VALIDATION_ERROR", f"Cannot sort by {sort_key}")
    stmt = stmt.order_by(col.desc() if desc else col.asc(), Account.id)
    group_by = body.get("group_by")
    q = (f.get("q") or "").strip()
    cols = body.get("balance_columns") or R.DEFAULT_BALANCE_COLUMNS
    if group_by:
        rows = (await s.execute(stmt.limit(5000))).all()
    else:
        rows = (await s.execute(stmt.limit(limit + 1).offset(off))).all()
    if q.isdigit() and len(q) > 4:
        rows = [r for r in rows if full_number_match(q, r[0], ctx)]
    has_more = (not group_by) and len(rows) > limit
    rows = rows[:limit] if not group_by else rows
    nicks = await nickname_map(s, ctx, [r[0].id for r in rows])
    items = [account_dict(a, b, le, nicks.get(a.id), cols) for a, b, le in rows]
    out: dict[str, Any] = {"items": items, "next_offset": off + limit if has_more else None}
    out["totals"] = await totals(s, ctx, f)
    out["total"] = out["totals"]["count"]
    if group_by:
        out["groups"] = await group_items(s, ctx, items, group_by)
        out["items"] = items if body.get("include_items", True) else []
    return out


async def group_items(s: AsyncSession, ctx: Ctx, items: list[dict], group_by: str) -> list[dict]:
    """Group rows by entity / account group / bank / currency / type / country / book / company with subtotals (ACCT-02)."""
    labels: dict[str, str] = {}
    members: dict[str, list[dict]] = defaultdict(list)
    ids = [i["id"] for i in items]
    if group_by == "account_group":
        gm = (await s.execute(select(AccountGroupMember.account_id, AccountGroup.id, AccountGroup.name).join(AccountGroup, AccountGroup.id == AccountGroupMember.group_id)
                              .where(AccountGroupMember.account_id.in_(ids), AccountGroup.company_id.in_(ctx.company_ids)))).all()
        by_acct: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for aid, gid, name in gm:
            by_acct[aid].append((gid, name))
        for i in items:
            gs = by_acct.get(i["id"]) or [("__none__", "Not in a group")]
            for gid, name in gs:
                labels[gid] = name
                members[gid].append(i)
    elif group_by == "book":
        bm = (await s.execute(select(BookAccount.account_id, Book.id, Book.name).join(Book, Book.id == BookAccount.book_id)
                              .where(BookAccount.account_id.in_(ids), Book.company_id.in_(ctx.company_ids)))).all()
        by_acct = defaultdict(list)
        for aid, bid, name in bm:
            by_acct[aid].append((bid, name))
        for i in items:
            for bid, name in by_acct.get(i["id"]) or [("__none__", "Not in a book")]:
                labels[bid] = name
                members[bid].append(i)
    else:
        company_names = {c.id: c.name for c in (await s.scalars(select(Company).where(Company.id.in_(ctx.company_ids)))).all()} if group_by == "company" else {}
        key_fn = {"legal_entity": lambda i: (i["legal_entity_id"], i["legal_entity"]), "bank": lambda i: (i["bank_name"], i["bank_name"]),
                  "currency": lambda i: (i["currency"], i["currency"]), "account_type": lambda i: (i["account_type"], dict(R.ACCOUNT_CATEGORIES).get(i["account_type"], i["account_type"])),
                  "country": lambda i: (i["country"], i["country"]), "company": lambda i: (i["company_id"], company_names.get(i["company_id"], i["company_id"]))}.get(group_by)
        if key_fn is None:
            raise AppError("VALIDATION_ERROR", f"Cannot group by {group_by}")
        for i in items:
            k, lab = key_fn(i)
            labels[k] = lab
            members[k].append(i)
    out = []
    for k, rows in members.items():
        led = sum(Decimal(r.get("base_current_ledger") or 0) for r in rows)
        av = sum(Decimal(r.get("base_current_available") or 0) for r in rows)
        by_ccy: dict[str, dict] = {}
        for r in rows:
            e = by_ccy.setdefault(r["currency"], {"currency": r["currency"], "count": 0, "current_ledger": Decimal(0), "current_available": Decimal(0)})
            e["count"] += 1
            e["current_ledger"] += Decimal((r.get("balances") or {}).get("current_ledger") or 0)
            e["current_available"] += Decimal((r.get("balances") or {}).get("current_available") or 0)
        out.append({"key": k, "label": labels[k], "count": len(rows), "base_current_ledger": money_str(led), "base_current_available": money_str(av),
                    "by_currency": [{**v, "current_ledger": money_str(v["current_ledger"]), "current_available": money_str(v["current_available"])} for v in by_ccy.values()],
                    "account_ids": [r["id"] for r in rows]})
    out.sort(key=lambda g: -abs(Decimal(g["base_current_ledger"])))
    return out


async def get_account(s: AsyncSession, ctx: Ctx, account_id: str, perm: str = "accounts.view") -> tuple[Account, AccountBalance | None, str]:
    row = (await s.execute(select(Account, AccountBalance, LegalEntity.name).join(AccountBalance, AccountBalance.account_id == Account.id, isouter=True)
                           .join(LegalEntity, LegalEntity.id == Account.legal_entity_id)
                           .where(Account.id == account_id, Account.company_id.in_(ctx.company_ids)))).first()
    if row is None:
        raise AppError("NOT_FOUND")
    ctx.need(perm, account_id)
    return row[0], row[1], row[2]


_ = (date, Company)
