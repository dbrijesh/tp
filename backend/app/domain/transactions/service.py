"""Transaction search engine (TXN-01..15): every TXN-11 filter, date options (5.5), keyset pagination, server-side totals and grouping."""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from cachetools import TTLCache
from rapidfuzz import fuzz, process
from sqlalchemy import BigInteger, Integer, Select, and_, cast, func, literal_column, or_, select, text, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.dates import DateSpec, resolve
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.http import conv, dec_cursor, enc_cursor
from app.core.types import from_minor
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, AccountGroupMember, BookAccount, Transaction, TransactionTag

T = Transaction
LEDGER = ("posted", "float", "returned")
DATE_FIELDS = {k: getattr(T, k) for k, _ in R.DATE_FIELDS["transactions"]}
SORT_COLS = {"posted_date": T.posted_date, "value_date": T.value_date, "amount": T.amount, "bai_type_code": T.bai_type_code, "rail": T.rail, "status": T.status,
             "counterparty_name": T.counterparty_name, "description": T.description, "check_number": T.check_number, "dc": T.dc, "currency": T.currency,
             "account_id": T.account_id, "bank_ref": T.bank_ref, "created_at": T.created_at, "risk_score": T.risk_score, "posted_at": T.posted_at,
             "base_amount": T.base_amount, "category": T.category}
KNOWN_FILTERS = {f["key"] for g in R.TXN_FILTER_CATALOGUE for f in g["filters"]} | {"account_id", "chips", "chip_over_amount", "include_non_business"}
_name_cache: TTLCache = TTLCache(maxsize=64, ttl=300)


def _fts_expr(text_: str, column: str | None = None) -> str:
    toks = [t for t in re.findall(r"[\w\-\.#/@]+", text_) if t]
    if not toks:
        raise AppError("VALIDATION_ERROR", "Enter at least one word to search for.")
    expr = " ".join('"' + t.replace('"', "") + '"*' for t in toks)
    return f"{column} : ({expr})" if column else expr


def _fts_cond(text_: str, column: str | None = None):  # noqa: ANN202
    sub = select(literal_column("rowid")).select_from(text("txn_fts")).where(text("txn_fts MATCH :fts").bindparams(fts=_fts_expr(text_, column)))
    return literal_column('"transaction".rowid').in_(sub)


async def _candidate_names(s: AsyncSession, ctx: Ctx) -> list[str]:
    key = tuple(sorted(ctx.company_ids))
    if key not in _name_cache:
        rows = (await s.scalars(select(T.counterparty_name).where(T.company_id.in_(ctx.company_ids), T.counterparty_name.is_not(None)).distinct().limit(20000))).all()
        _name_cache[key] = [r for r in rows if r]
    return _name_cache[key]


async def fuzzy_names(s: AsyncSession, ctx: Ctx, q: str, threshold: int = 72) -> list[str]:
    names = await _candidate_names(s, ctx)
    hits = process.extract(q, names, scorer=fuzz.WRatio, score_cutoff=threshold, limit=200)
    return [h[0] for h in hits]


def _money(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception as e:  # noqa: BLE001
        raise AppError("VALIDATION_ERROR", f"'{v}' is not a valid amount.") from e


def resolve_date(f: dict, ctx: Ctx) -> tuple[Any, date | None, date | None]:
    d = f.get("date")
    if not d:
        return None, None, None
    field = d.get("field") or "posted_date"
    if field not in DATE_FIELDS:
        raise AppError("VALIDATION_ERROR", f"Unknown date field {field}")
    spec = DateSpec(preset=d.get("preset"), from_date=d.get("from"), to_date=d.get("to"), month=d.get("month"), quarter=d.get("quarter"), year=d.get("year"))
    lo, hi = resolve(spec, int(ctx.setting("fiscal_year_start_month", 1)))
    return DATE_FIELDS[field], lo, hi


async def apply_filters(s: AsyncSession, ctx: Ctx, stmt: Select, f: dict) -> Select:  # noqa: C901
    unknown = set(f) - KNOWN_FILTERS
    if unknown:
        raise AppError("VALIDATION_ERROR", f"Unknown filter: {sorted(unknown)[0]}")
    w: list[Any] = [T.company_id.in_(ctx.company_ids)]
    allowed = ents.allowed_accounts(ctx.ent, "accounts.view")
    if allowed is not None:
        w.append(T.account_id.in_(allowed))
    # ---- scope
    accts = []
    if f.get("account_ids"):
        w.append(T.account_id.in_(f["account_ids"]))
    if f.get("account_id"):
        w.append(T.account_id == f["account_id"])
    if f.get("company_ids"):
        w.append(T.company_id.in_([c for c in f["company_ids"] if c in ctx.company_ids]))
    if f.get("group_ids"):
        w.append(T.account_id.in_(select(AccountGroupMember.account_id).where(AccountGroupMember.group_id.in_(f["group_ids"]))))
    if f.get("book_ids"):
        w.append(T.account_id.in_(select(BookAccount.account_id).where(BookAccount.book_id.in_(f["book_ids"]))))
    for key, col in (("legal_entity_ids", Account.legal_entity_id), ("banks", Account.bank_name), ("account_types", Account.account_type),
                     ("account_subtypes", Account.account_subtype), ("countries", Account.country)):
        if f.get(key):
            accts.append(col.in_(f[key]))
    if accts:
        w.append(T.account_id.in_(select(Account.id).where(Account.company_id.in_(ctx.company_ids), *accts)))
    if f.get("currencies"):
        w.append(T.currency.in_(f["currencies"]))
    # ---- dates
    col, lo, hi = resolve_date(f, ctx)
    if col is not None:
        if lo:
            w.append(col >= lo.isoformat())
        if hi:
            w.append(col <= hi.isoformat())
        if (f.get("date") or {}).get("include_non_business") is False or f.get("include_non_business") is False:
            hol = [d.isoformat() for d in _non_business_days(lo, hi)]
            if hol:
                w.append(T.posted_date.not_in(hol))
        ta = (f.get("date") or {}).get("time_after") or f.get("time_after")
        if ta:
            h, m = (int(x) for x in ta.split(":"))
            utc_h = (h + 4) % 24  # bank time ET -> UTC (EDT); intraday views only
            w.append(func.substr(T.posted_at, 12, 5) >= f"{utc_h:02d}:{m:02d}")
    if f.get("file_received"):
        fr = f["file_received"]
        spec = DateSpec(preset=fr.get("preset"), from_date=fr.get("from"), to_date=fr.get("to"))
        flo, fhi = resolve(spec)
        if flo:
            w.append(T.file_received_date >= flo.isoformat())
        if fhi:
            w.append(T.file_received_date <= fhi.isoformat())
    # ---- status / direction / amount
    if f.get("statuses"):
        w.append(T.status.in_(f["statuses"]))
    if f.get("dc"):
        w.append(T.dc == f["dc"])
    acol = T.base_amount if f.get("amount_in_base") else T.amount
    for key, op in (("amount_min", "ge"), ("amount_max", "le"), ("amount_gt", "gt"), ("amount_lt", "lt"), ("amount_exact", "eq")):
        if f.get(key) not in (None, ""):
            v = _money(f[key])
            w.append({"ge": acol >= v, "le": acol <= v, "gt": acol > v, "lt": acol < v, "eq": acol == v}[op])
    if f.get("round_only"):
        w.append(type_coerce(T.amount, BigInteger) % 10_000_000 == 0)  # whole multiples of 1,000
    # ---- rail / sub-type / type
    if f.get("rails"):
        w.append(T.rail.in_(f["rails"]))
    if f.get("sec_codes"):
        w.append(T.sec_code.in_(f["sec_codes"]))
    if f.get("addenda_types"):
        a = f["addenda_types"]
        conds = [T.addenda_type.in_([x for x in a if x != "none"])] if [x for x in a if x != "none"] else []
        if "none" in a:
            conds.append(or_(T.addenda_type.is_(None), T.addenda_type == "none"))
        w.append(or_(*conds))
    if f.get("same_day") in ("true", "false", True, False):
        w.append(T.same_day.is_(f["same_day"] in ("true", True)))
    if f.get("wire_types"):
        w.append(and_(T.rail.in_(("wire", "intl_wire")), T.rail_subtype.in_(f["wire_types"])))
    if f.get("instant_types"):
        w.append(and_(T.rail.in_(("rtp", "fednow")), T.rail_subtype.in_(f["instant_types"])))
    if f.get("bai_codes"):
        w.append(T.bai_type_code.in_(f["bai_codes"]))
    if f.get("bai_groups"):
        w.append(T.bai_group.in_(f["bai_groups"]))
    if f.get("categories"):
        w.append(T.category.in_(f["categories"]))
    # ---- references (prefix match is index-friendly; exact for unique IDs)
    for key, col2 in (("bank_ref", T.bank_ref), ("customer_ref", T.customer_ref), ("end_to_end_id", T.end_to_end_id), ("uetr", T.uetr), ("trace_number", T.trace_number),
                      ("ach_company_id", T.ach_company_id), ("ach_entry_desc", T.ach_entry_desc), ("batch_number", T.batch_number), ("file_name", T.file_name),
                      ("lockbox_number", T.lockbox_number), ("deposit_ticket", T.deposit_ticket)):
        if f.get(key):
            w.append(col2.like(f"{str(f[key]).strip()}%"))
    if f.get("imad"):
        w.append(or_(T.imad.like(f"{f['imad']}%"), T.omad.like(f"{f['imad']}%")))
    # ---- checks
    if f.get("check_number"):
        w.append(T.check_number == str(f["check_number"]))
    if f.get("check_from") or f.get("check_to"):
        c = cast(T.check_number, Integer)
        w.append(T.check_number.is_not(None))
        if f.get("check_from"):
            w.append(c >= int(f["check_from"]))
        if f.get("check_to"):
            w.append(c <= int(f["check_to"]))
    if f.get("has_image") is True:
        w.append(T.image_front_key.is_not(None))
    elif f.get("has_image") is False:
        w.append(T.image_front_key.is_(None))
    if f.get("pp_status"):
        w.append(T.pp_status.in_(f["pp_status"]))
    if f.get("stop_hit") is True:
        w.append(T.stop_hit.is_(True))
    # ---- counterparty
    if f.get("counterparty"):
        names = await fuzzy_names(s, ctx, f["counterparty"])
        w.append(T.counterparty_name.in_(names) if names else T.counterparty_name == "\x00no-match")
    if f.get("counterparty_last4"):
        w.append(T.counterparty_account_last4 == f["counterparty_last4"])
    if f.get("counterparty_bank"):
        w.append(T.counterparty_bank.ilike(f"%{f['counterparty_bank']}%"))
    if f.get("counterparty_country"):
        w.append(T.counterparty_country == f["counterparty_country"].upper())
    if f.get("originator"):
        w.append(or_(T.ach_company_name.ilike(f"%{f['originator']}%"), T.ach_company_id == f["originator"]))
    if f.get("ultimate_party"):
        w.append(T.ultimate_party.ilike(f"%{f['ultimate_party']}%"))
    # ---- text (FTS5)
    if f.get("q"):
        w.append(_fts_cond(f["q"], "{description counterparty_name}"))
    if f.get("remittance"):
        w.append(_fts_cond(f["remittance"], "remittance_text"))
    if f.get("addenda"):
        w.append(_fts_cond(f["addenda"], "addenda_text"))
    # ---- origination
    if f.get("originated_in_portal") is not None:
        w.append(T.originated_in_portal.is_(bool(f["originated_in_portal"])))
    if f.get("initiated_by"):
        w.append(T.initiated_by == f["initiated_by"])
    if f.get("template_id"):
        w.append(T.template_id == f["template_id"])
    if f.get("recurring_series_id"):
        w.append(T.recurring_series_id == f["recurring_series_id"])
    if f.get("origination_channel"):
        w.append(T.origination_channel.in_(f["origination_channel"]))
    # ---- reconciliation
    if f.get("reconciled") is not None:
        w.append(T.reconciled.is_(bool(f["reconciled"])))
    if f.get("tag"):
        w.append(T.id.in_(select(TransactionTag.transaction_id).where(TransactionTag.company_id.in_(ctx.company_ids), TransactionTag.tag == f["tag"])))
    if f.get("has_note") is not None:
        w.append(T.has_note.is_(bool(f["has_note"])))
    if f.get("matched_invoice") is True:
        w.append(T.matched_invoice.is_not(None))
    elif f.get("matched_invoice") is False:
        w.append(T.matched_invoice.is_(None))
    if f.get("dispute_open") is not None:
        w.append(T.dispute_open.is_(bool(f["dispute_open"])))
    # ---- risk
    if f.get("risk_bands"):
        bands = {b[0]: (b[1], b[2]) for b in R.RISK_BANDS}
        w.append(or_(*[and_(T.risk_score >= bands[b][0], T.risk_score <= bands[b][1]) for b in f["risk_bands"] if b in bands]))
    if f.get("flagged") is not None:
        w.append(T.flagged.is_(bool(f["flagged"])))
    if f.get("has_fraud_case") is True:
        w.append(T.fraud_case_id.is_not(None))
    elif f.get("has_fraud_case") is False:
        w.append(T.fraud_case_id.is_(None))
    if f.get("source_formats"):
        w.append(T.source_format.in_(f["source_formats"]))
    # ---- quick chips (TXN-15)
    for chip in f.get("chips") or []:
        w.append({"debits": T.dc == "D", "credits": T.dc == "C", "ach": T.rail == "ach", "wires": T.rail.in_(("wire", "intl_wire")),
                  "checks": T.rail.in_(("check_paid", "check_deposit")), "instant": T.rail.in_(("rtp", "fednow")), "pending": T.status == "pending",
                  "over_x": T.amount >= _money(f.get("chip_over_amount") or 100000), "unreconciled": T.reconciled.is_(False),
                  "with_notes": T.has_note.is_(True)}[chip])
    return stmt.where(and_(*w))


def _non_business_days(lo: date | None, hi: date | None) -> list[date]:
    if not lo or not hi:
        return []
    out, cur = [], lo
    while cur <= hi:
        if not calendars.is_business_day("USD-FED", cur):
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _order(sort: list[dict] | None) -> list[tuple[Any, bool, str]]:
    sort = sort or [{"col": "posted_date", "dir": "desc"}]
    out = []
    for s_ in sort:
        c = SORT_COLS.get(s_["col"])
        if c is None:
            raise AppError("VALIDATION_ERROR", f"Cannot sort by {s_['col']}")
        out.append((c, s_.get("dir", "asc") == "desc", s_["col"]))
    if not any(o[2] == "posted_date" for o in out) and False:
        pass
    return out


def _keyset(order: list[tuple[Any, bool, str]], last: list) -> Any:
    """(c1,c2,...,id) lexicographic comparison, honouring per-column direction (keyset pagination)."""
    cols = [(c, d) for c, d, _ in order] + [(T.id, order[0][1])]
    conds = []
    for i, (c, desc) in enumerate(cols):
        v = last[i]
        if v is None:
            continue
        if c is T.amount or c is T.base_amount:
            v = Decimal(str(v))
        eq = [(cols[j][0] == (Decimal(str(last[j])) if cols[j][0] in (T.amount, T.base_amount) else last[j])) for j in range(i) if last[j] is not None]
        conds.append(and_(*eq, (c < v) if desc else (c > v)))
    return or_(*conds) if conds else None


def effect(t: Transaction) -> Decimal:
    if t.status not in LEDGER:
        return Decimal(0)
    return t.amount if t.dc == "C" else -t.amount


async def search(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    f = body.get("filters") or {}
    limit = int(body.get("limit", 100))
    if limit not in (50, 100, 250, 500):
        limit = min(max(limit, 1), 500)
    order = _order(body.get("sort"))
    cur = dec_cursor(body.get("cursor"))
    stmt = select(T, Account.nickname, Account.account_number_last4, Account.currency).join(Account, Account.id == T.account_id)
    stmt = await apply_filters(s, ctx, stmt, f)
    if cur and cur.get("last"):
        k = _keyset(order, cur["last"])
        if k is not None:
            stmt = stmt.where(k)
    ob = [(c.desc() if d else c.asc()) for c, d, _ in order] + [T.id.desc() if order[0][1] else T.id.asc()]
    rows = (await s.execute(stmt.order_by(*ob).limit(limit + 1))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [_txn_dict(t, nick, last4) for t, nick, last4, _ in rows]
    next_cursor = None
    if has_more and rows:
        t = rows[-1][0]
        last = [conv(getattr(t, c_name if c_name in SORT_COLS else "posted_date")) for _, _, c_name in order] + [t.id]
        next_cursor = enc_cursor({"last": last})
    out: dict[str, Any] = {"items": items, "next_cursor": next_cursor, "limit": limit}
    if body.get("with_total"):
        out["total"] = await count(s, ctx, f)
    # running balances for the single-account case (TXN-14); exact because the baseline is computed from unfiltered history
    if items and body.get("running_balance") and _single_account(f):
        await _running(s, ctx, f, rows, items, order)
    tags = {}
    if items:
        tg = (await s.execute(select(TransactionTag.transaction_id, TransactionTag.tag).where(TransactionTag.transaction_id.in_([i["id"] for i in items])))).all()
        for tid, tag in tg:
            tags.setdefault(tid, []).append(tag)
    for i in items:
        i["tags"] = tags.get(i["id"], [])
    return out


def _single_account(f: dict) -> str | None:
    ids = f.get("account_ids") or ([f["account_id"]] if f.get("account_id") else [])
    extra = set(f) - {"account_ids", "account_id", "date"}
    return ids[0] if len(ids) == 1 and not extra else None


async def _running(s: AsyncSession, ctx: Ctx, f: dict, rows: list, items: list[dict], order: list) -> None:
    if not (order[0][2] == "posted_date" and order[0][1] and len(order) == 1):
        return
    aid = _single_account(f)
    bal = await s.get(AccountBalance, aid)
    if bal is None:
        return
    first = rows[0][0]
    newer = await s.execute(select(T.dc, T.status, func.sum(type_coerce(T.amount, BigInteger))).where(
        T.account_id == aid, T.status.in_(LEDGER), or_(T.posted_date > first.posted_date, and_(T.posted_date == first.posted_date, T.id > first.id))).group_by(T.dc, T.status))
    newer_sum = Decimal(0)
    for dc, _st, tot in newer.all():
        v = from_minor(tot) or Decimal(0)
        newer_sum += v if dc == "C" else -v
    run = bal.current_ledger - newer_sum
    held = bal.total_float + bal.hold_amount
    for (t, *_r), it in zip(rows, items, strict=False):
        it["running_ledger"] = format(run, "f")
        it["running_available"] = format(run - held, "f")
        run -= effect(t)


async def count(s: AsyncSession, ctx: Ctx, f: dict) -> int:
    stmt = await apply_filters(s, ctx, select(func.count()).select_from(T), f)
    return (await s.scalar(stmt)) or 0


def _txn_dict(t: Transaction, nick: str | None, last4: str | None) -> dict:
    d = {c.key: conv(getattr(t, c.key)) for c in T.__table__.columns if c.key in T.__mapper__.column_attrs}
    d["account"] = nick or f"••••{last4}"
    d["account_last4"] = last4
    d["bai_description"] = R.BAI2_CODES.get(t.bai_type_code, ("", "", ""))[1]
    d["signed_amount"] = format(t.amount if t.dc == "C" else -t.amount, "f")
    d["has_image"] = bool(t.image_front_key)
    return d


GROUPS = {"date": T.posted_date, "account": T.account_id, "bai": T.bai_type_code, "counterparty": T.counterparty_name, "rail": T.rail, "sec": T.sec_code,
          "status": T.status, "bai_group": T.bai_group, "currency": T.currency, "category": T.category}


async def totals(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    """TXN-06: grand totals and counts for the FULL filtered set, computed server-side (separate query, loaded in parallel by the UI)."""
    f = body.get("filters") or {}
    amt = type_coerce(T.amount, BigInteger)
    base = type_coerce(T.base_amount, BigInteger)
    base_stmt = await apply_filters(s, ctx, select(T.dc, T.currency, func.count(), func.sum(amt), func.sum(base)).select_from(T).group_by(T.dc, T.currency), f)
    rows = (await s.execute(base_stmt)).all()
    out = {"count": 0, "debit_count": 0, "credit_count": 0, "debit_total_base": Decimal(0), "credit_total_base": Decimal(0), "by_currency": {}}
    for dc, ccy, n, tot, btot in rows:
        e = out["by_currency"].setdefault(ccy, {"currency": ccy, "debit_count": 0, "credit_count": 0, "debit_total": Decimal(0), "credit_total": Decimal(0)})
        v, bv = from_minor(tot) or Decimal(0), from_minor(btot) or Decimal(0)
        out["count"] += n
        if dc == "D":
            e["debit_count"] += n
            e["debit_total"] += v
            out["debit_count"] += n
            out["debit_total_base"] += bv
        else:
            e["credit_count"] += n
            e["credit_total"] += v
            out["credit_count"] += n
            out["credit_total_base"] += bv
    out["net_base"] = out["credit_total_base"] - out["debit_total_base"]
    out["by_currency"] = [{**v, "net": v["credit_total"] - v["debit_total"]} for v in out["by_currency"].values()]
    gb = body.get("group_by")
    if gb:
        col = GROUPS.get(gb)
        if col is None:
            raise AppError("VALIDATION_ERROR", f"Cannot group by {gb}")
        lim = min(int(body.get("group_limit", 500)), 5000)
        off = int((dec_cursor(body.get("group_cursor")) or {}).get("o", 0))
        gstmt = await apply_filters(s, ctx, select(col, T.dc, func.count(), func.sum(base)).select_from(T).group_by(col, T.dc), f)
        grows = (await s.execute(gstmt)).all()
        groups: dict[Any, dict] = {}
        for k, dc, n, bt in grows:
            g = groups.setdefault(k, {"key": k, "count": 0, "debit_count": 0, "credit_count": 0, "debit_total_base": Decimal(0), "credit_total_base": Decimal(0)})
            v = from_minor(bt) or Decimal(0)
            g["count"] += n
            g["debit_count" if dc == "D" else "credit_count"] += n
            g["debit_total_base" if dc == "D" else "credit_total_base"] += v
        glist = sorted(groups.values(), key=lambda g: (str(g["key"]) if gb in ("date",) else -(g["debit_total_base"] + g["credit_total_base"])), reverse=(gb == "date"))
        for g in glist:
            g["net_base"] = g["credit_total_base"] - g["debit_total_base"]
        if gb == "account":
            names = dict((await s.execute(select(Account.id, func.coalesce(Account.nickname, Account.account_number_last4)).where(Account.id.in_([g["key"] for g in glist])))).all())
            for g in glist:
                g["label"] = names.get(g["key"], g["key"])
        elif gb == "bai":
            for g in glist:
                g["label"] = f"{g['key']} {R.BAI2_CODES.get(g['key'], ('', '', ''))[1]}"
        out["groups"] = glist[off:off + lim]
        out["group_count"] = len(glist)
        out["next_group_cursor"] = enc_cursor({"o": off + lim}) if off + lim < len(glist) else None
    return {k: conv(v) for k, v in out.items()}


async def analytics(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    """Charts view (TXN-12/16): inflow vs outflow by day/week/month, top counterparties, mix by rail."""
    f = body.get("filters") or {}
    kind = body.get("kind", "flow")
    base = type_coerce(T.base_amount, BigInteger)
    if kind == "flow":
        gran = body.get("granularity", "day")
        key = {"day": T.posted_date, "month": func.substr(T.posted_date, 1, 7), "week": func.strftime("%Y-W%W", T.posted_date)}[gran]
        stmt = await apply_filters(s, ctx, select(key, T.dc, func.sum(base)).select_from(T).where(T.status.in_(LEDGER)).group_by(key, T.dc).order_by(key), f)
        series: dict[str, dict] = {}
        for k, dc, tot in (await s.execute(stmt)).all():
            e = series.setdefault(k, {"period": k, "inflow": Decimal(0), "outflow": Decimal(0)})
            e["inflow" if dc == "C" else "outflow"] += from_minor(tot) or Decimal(0)
        return {"kind": kind, "series": [{k: conv(v) for k, v in e.items()} for e in series.values()]}
    if kind == "top_counterparties":
        stmt = await apply_filters(s, ctx, select(T.counterparty_name, T.dc, func.sum(base), func.count()).select_from(T).where(T.counterparty_name.is_not(None), T.status.in_(LEDGER))
                                   .group_by(T.counterparty_name, T.dc), f)
        agg: dict[tuple[str, str], tuple[Decimal, int]] = {}
        for nme, dc, tot, n in (await s.execute(stmt)).all():
            agg[(nme, dc)] = (from_minor(tot) or Decimal(0), n)
        out = {"out": [], "in": []}
        for (nme, dc), (tot, n) in agg.items():
            out["out" if dc == "D" else "in"].append({"name": nme, "total": conv(tot), "count": n})
        for k in out:
            out[k].sort(key=lambda r: -Decimal(r["total"]))
            out[k] = out[k][:int(body.get("top", 10))]
        return {"kind": kind, **out}
    if kind == "rail_mix":
        stmt = await apply_filters(s, ctx, select(T.rail, func.sum(base), func.count()).select_from(T).where(T.status.in_(LEDGER)).group_by(T.rail), f)
        return {"kind": kind, "items": sorted([{"rail": r, "total": conv(from_minor(tot) or Decimal(0)), "count": n} for r, tot, n in (await s.execute(stmt)).all()],
                                              key=lambda x: -Decimal(x["total"]))}
    if kind == "heatmap":
        metric = body.get("metric", "volume")
        stmt = await apply_filters(s, ctx, select(T.posted_date, T.dc, func.count(), func.sum(base)).select_from(T).where(T.status.in_(LEDGER)).group_by(T.posted_date, T.dc), f)
        days: dict[str, dict] = {}
        for d, dc, n, tot in (await s.execute(stmt)).all():
            e = days.setdefault(d, {"date": d, "count": 0, "net": Decimal(0)})
            e["count"] += n
            v = from_minor(tot) or Decimal(0)
            e["net"] += v if dc == "C" else -v
        return {"kind": kind, "metric": metric, "days": [{"date": d["date"], "count": d["count"], "net": conv(d["net"])} for d in sorted(days.values(), key=lambda x: x["date"])]}
    raise AppError("VALIDATION_ERROR", f"Unknown analytics kind {kind}")


async def statement_view(s: AsyncSession, ctx: Ctx, account_id: str, lo: date, hi: date) -> dict:
    """Statement-style view: opening balance, lines with running balance, closing balance (TXN-12 #11)."""
    from app.models.accounts import BalanceSnapshot

    a = await s.get(Account, account_id)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND")
    ctx.need("transactions.view", account_id)
    prev = calendars.prev_business_day("USD-FED", lo)
    snap = await s.get(BalanceSnapshot, (account_id, prev.isoformat(), "015"))
    opening = snap.amount if snap else Decimal(0)
    rows = (await s.scalars(select(T).where(T.account_id == account_id, T.posted_date >= lo.isoformat(), T.posted_date <= hi.isoformat())
                            .order_by(T.posted_date, T.posted_at, T.id).limit(20000))).all()
    run = opening
    lines = []
    for t in rows:
        e = effect(t)
        run += e
        lines.append({**_txn_dict(t, a.nickname, a.account_number_last4), "running_ledger": format(run, "f"), "effect": format(e, "f")})
    return {"account": {"id": a.id, "nickname": a.nickname, "currency": a.currency, "last4": a.account_number_last4}, "from": lo.isoformat(), "to": hi.isoformat(),
            "opening_balance": format(opening, "f"), "closing_balance": format(run, "f"), "count": len(lines), "lines": lines}
