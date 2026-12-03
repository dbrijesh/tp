"""Payment Centre search, filters, tabs, views and totals (PAY-07, PAY-08, PAY-24, PAY-25)."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz, process
from sqlalchemy import BigInteger, Select, and_, func, or_, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.dates import DateSpec, resolve
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.http import conv, dec_cursor, enc_cursor
from app.core.types import from_minor
from app.domain.approvals import service as approvals
from app.models.accounts import Account, AccountGroupMember, BookAccount
from app.models.ops import ApprovalAction, ApprovalRequest, ApprovalRule
from app.models.payments import FileImport, Payee, PayeeAccount, Payment

P = Payment
DATE_COLS = {k: getattr(P, k) for k, _ in R.DATE_FIELDS["payments"]}
SORT = {"value_date": P.value_date, "created_at": P.created_at, "updated_at": P.updated_at, "amount": P.amount, "status": P.status, "reference": P.reference, "payee_name": P.payee_name,
        "rail": P.rail, "base_amount": P.base_amount, "submitted_at": P.submitted_at}
KNOWN = {f["key"] for g in R.PAYMENT_FILTER_CATALOGUE for f in g["filters"]} | {"tab", "chips"}

TABS: dict[str, list[str] | None] = {
    "drafts": ["DRAFT"], "scheduled": ["SCHEDULED"], "in_process": ["APPROVED", "PENDING_RELEASE", "SCREENING", "VALIDATING", "ON_HOLD", "TRANSMITTED", "ACKNOWLEDGED"],
    "awaiting_transmission": ["AWAITING_TRANSMISSION"], "completed": ["COMPLETED"],
    "rejected_returned": ["REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "FORMAT_REJECTED", "RETURNED", "EXPIRED", "RECALLED", "REVERSED", "CANCELLED"], "all": None,
}


async def _mine_ids(s: AsyncSession, ctx: Ctx) -> set[str]:
    inbox = await approvals.inbox(s, ctx, limit=5000, scope="mine", object_type="payment")
    return {i["object_id"] for i in inbox["items"]}


async def apply_filters(s: AsyncSession, ctx: Ctx, stmt: Select, f: dict) -> Select:  # noqa: C901
    unknown = set(f) - KNOWN
    if unknown:
        raise AppError("VALIDATION_ERROR", f"Unknown filter: {sorted(unknown)[0]}")
    w: list[Any] = [P.company_id.in_(ctx.company_ids), P.status != "DELETED"]
    tab = f.get("tab")
    if tab == "pending_mine":
        ids = await _mine_ids(s, ctx)
        w += [P.status == "PENDING_APPROVAL", P.id.in_(ids or {"-"})]
    elif tab == "pending_others":
        ids = await _mine_ids(s, ctx)
        w += [P.status == "PENDING_APPROVAL"] + ([P.id.not_in(ids)] if ids else [])
    elif tab and tab in TABS and TABS[tab]:
        w.append(P.status.in_(TABS[tab]))
    elif tab and tab not in TABS and tab not in ("pending_mine", "pending_others"):
        raise AppError("VALIDATION_ERROR", f"Unknown tab {tab}")
    # classification
    if f.get("rails"):
        w.append(P.rail.in_(f["rails"]))
    if f.get("type_tree"):
        conds = []
        for node in f["type_tree"]:
            if isinstance(node, str):
                parts = node.split("/")
                node = {"rail": parts[0], "payment_type": parts[1] if len(parts) > 1 else None, "payment_subtype": parts[2] if len(parts) > 2 else None}
            c = [P.rail == node["rail"]]
            if node.get("payment_type"):
                c.append(P.payment_type == node["payment_type"])
            if node.get("payment_subtype"):
                c.append(P.payment_subtype == node["payment_subtype"])
            conds.append(and_(*c))
        w.append(or_(*conds))
    if f.get("sec_codes"):
        w.append(P.sec_code.in_(f["sec_codes"]))
    if f.get("addenda_types"):
        a = f["addenda_types"]
        conds = [P.addenda_type.in_([x for x in a if x != "none"])] if [x for x in a if x != "none"] else []
        if "none" in a:
            conds.append(P.addenda_type.is_(None))
        w.append(or_(*conds))
    if f.get("same_day") in ("true", "false", True, False):
        w.append(P.same_day_ach.is_(f["same_day"] in ("true", True)))
    if f.get("b2c"):
        w.append(P.is_b2c.is_(f["b2c"] == "b2c"))
        w.append(P.rail.in_(("ach_credit", "ach_debit")))
    if f.get("credit_debit"):
        w.append(P.rail == ("ach_credit" if f["credit_debit"] == "credit" else "ach_debit")) if f["credit_debit"] in ("credit", "debit") else None
    if f.get("international"):
        w.append(P.international.is_(f["international"] == "international"))
    if f.get("currencies"):
        w.append(P.currency.in_(f["currencies"]))
    if f.get("countries"):
        w.append(P.country.in_(f["countries"]))
    # status
    if f.get("statuses"):
        w.append(P.status.in_(f["statuses"]))
    if f.get("status_group"):
        g = R.STATUS_GROUPS.get(f["status_group"])
        if not g:
            raise AppError("VALIDATION_ERROR", "Unknown status group.")
        w.append(P.status.in_(g))
    # approval
    ap = f.get("approval")
    if ap in ("pending_mine", "pending_others"):
        ids = await _mine_ids(s, ctx)
        w.append(P.status == "PENDING_APPROVAL")
        w.append(P.id.in_(ids or {"-"}) if ap == "pending_mine" else (P.id.not_in(ids) if ids else P.status == "PENDING_APPROVAL"))
    elif ap in ("approved_by_me", "rejected_by_me"):
        act = "approve" if ap == "approved_by_me" else "reject"
        sub = select(ApprovalRequest.object_id).join(ApprovalAction, ApprovalAction.request_id == ApprovalRequest.id).where(
            ApprovalRequest.object_type == "payment", ApprovalAction.user_id == ctx.user_id, ApprovalAction.action == act)
        w.append(P.id.in_(sub))
    if f.get("approval_level") not in (None, ""):
        w.append(P.id.in_(select(ApprovalRequest.object_id).where(ApprovalRequest.object_type == "payment", ApprovalRequest.status == "pending", ApprovalRequest.current_level == int(f["approval_level"]) - 1)))
    if f.get("approval_rule"):
        w.append(P.id.in_(select(ApprovalRequest.object_id).join(ApprovalRule, ApprovalRule.id == ApprovalRequest.rule_id).where(ApprovalRequest.object_type == "payment",
                                                                                                                                ApprovalRule.name.ilike(f"%{f['approval_rule']}%"))))
    # people
    for key, col in (("created_by", P.created_by), ("approved_by", P.approved_by), ("released_by", P.released_by), ("cancelled_by", P.cancelled_by)):
        if f.get(key):
            w.append(col == f[key])
    if f.get("mine"):
        w.append(P.created_by == ctx.user_id)
    # accounts
    if f.get("account_ids"):
        w.append(P.debit_account_id.in_(f["account_ids"]))
    if f.get("group_ids"):
        w.append(P.debit_account_id.in_(select(AccountGroupMember.account_id).where(AccountGroupMember.group_id.in_(f["group_ids"]))))
    if f.get("legal_entity_ids"):
        w.append(P.debit_account_id.in_(select(Account.id).where(Account.legal_entity_id.in_(f["legal_entity_ids"]))))
    if f.get("book_ids"):
        w.append(P.debit_account_id.in_(select(BookAccount.account_id).where(BookAccount.book_id.in_(f["book_ids"]))))
    # payee
    if f.get("payee"):
        names = [r[0] for r in (await s.execute(select(P.payee_name).where(P.company_id.in_(ctx.company_ids), P.payee_name.is_not(None)).distinct().limit(10000))).all()]
        hits = [h[0] for h in process.extract(f["payee"], names, scorer=fuzz.WRatio, score_cutoff=72, limit=100)]
        w.append(P.payee_name.in_(hits) if hits else P.payee_name == "\x00")
    if f.get("payee_type"):
        w.append(P.payee_id.in_(select(Payee.id).where(Payee.type == f["payee_type"])))
    if f.get("payee_last4"):
        w.append(P.one_time_payee_json["last4"].as_string() == f["payee_last4"])
    if f.get("beneficiary_bank"):
        v = f["beneficiary_bank"]
        w.append(or_(P.one_time_payee_json["bank_name"].as_string().ilike(f"%{v}%"), P.one_time_payee_json["bic"].as_string().like(f"{v.upper()}%"), P.one_time_payee_json["routing_number"].as_string() == v))
    if f.get("beneficiary_country"):
        w.append(P.country == f["beneficiary_country"].upper())
    if f.get("new_payee") is True:
        w.append(or_(P.payee_id.is_(None), P.payee_id.in_(select(Payee.id).where(Payee.last_paid_at.is_(None)))))
    elif f.get("new_payee") is False:
        w.append(P.payee_id.in_(select(Payee.id).where(Payee.last_paid_at.is_not(None))))
    if f.get("payee_cool_off") is True:
        w.append(P.payee_id.in_(select(Payee.id).where(Payee.cool_off_until > clock.now())))
    # amount
    col = P.base_amount if f.get("amount_in_base") else P.amount
    for key, op in (("amount_exact", "eq"), ("amount_min", "ge"), ("amount_max", "le")):
        if f.get(key) not in (None, ""):
            v = Decimal(str(f[key]))
            w.append({"eq": col == v, "ge": col >= v, "le": col <= v}[op])
    # dates
    d = f.get("date")
    if d:
        field = d.get("field") or "created_at"
        if field not in DATE_COLS:
            raise AppError("VALIDATION_ERROR", f"Unknown date field {field}")
        lo, hi = resolve(DateSpec(preset=d.get("preset"), from_date=d.get("from"), to_date=d.get("to"), month=d.get("month"), quarter=d.get("quarter"), year=d.get("year")),
                         int(ctx.setting("fiscal_year_start_month", 1)))
        c = DATE_COLS[field]
        if lo:
            w.append(c >= lo.isoformat())
        if hi:
            w.append(c <= (hi.isoformat() + "T23:59:59.999Z" if field in ("created_at", "updated_at", "submitted_at", "approved_at", "transmitted_at", "completed_at", "returned_at") else hi.isoformat()))
    # source
    if f.get("entry_modes"):
        w.append(P.entry_mode.in_(f["entry_modes"]))
    for key, col2 in (("template_id", P.template_id), ("template_group_id", P.template_group_id), ("recurring_series_id", P.recurring_series_id), ("batch_id", P.batch_id), ("api_client", P.api_client)):
        if f.get(key):
            w.append(col2 == f[key])
    for key in ("import_name", "file_name"):
        if f.get(key):
            w.append(P.file_import_id.in_(select(FileImport.id).where(FileImport.filename.ilike(f"%{f[key]}%"))))
    # references
    for key, col3 in (("reference", P.reference), ("customer_reference", P.customer_reference), ("e2e_id", P.e2e_id), ("iso_message_id", P.iso_message_id), ("uetr", P.uetr),
                      ("trace_number", P.trace_number), ("ach_batch_number", P.ach_batch_number), ("ach_entry_desc", P.ach_entry_desc)):
        if f.get(key):
            w.append(col3.like(f"{str(f[key]).strip()}%"))
    if f.get("imad"):
        w.append(or_(P.imad.like(f"{f['imad']}%"), P.omad.like(f"{f['imad']}%")))
    # exceptions
    for key, col4 in (("return_code", P.return_code), ("noc_code", P.noc_code), ("reject_code", P.reject_code)):
        if f.get(key):
            w.append(col4 == f[key].upper())
    if f.get("format_rejected") is True:
        w.append(or_(P.status == "FORMAT_REJECTED", P.format_error_json.is_not(None)))
    if f.get("hold_types"):
        w.append(P.hold_type.in_(f["hold_types"]))
    # risk
    if f.get("risk_bands"):
        w.append(P.risk_band.in_(f["risk_bands"]))
    if f.get("flagged") is not None:
        w.append(P.flagged.is_(bool(f["flagged"])))
    if f.get("has_fraud_case") is True:
        w.append(P.fraud_case_id.is_not(None))
    elif f.get("has_fraud_case") is False:
        w.append(P.fraud_case_id.is_(None))
    # fees / fx
    if f.get("fee_min") not in (None, ""):
        w.append(P.fee_amount >= Decimal(str(f["fee_min"])))
    if f.get("fee_max") not in (None, ""):
        w.append(P.fee_amount <= Decimal(str(f["fee_max"])))
    if f.get("fx_deal"):
        w.append(P.fx_deal_id.in_(select(__import__("app.models.payments", fromlist=["FxDeal"]).FxDeal.id).where(__import__("app.models.payments", fromlist=["FxDeal"]).FxDeal.deal_reference.like(f"{f['fx_deal']}%"))))
    if f.get("fx") == "fx":
        w.append(P.fx_rate.is_not(None))
    elif f.get("fx") == "same_currency":
        w.append(P.fx_rate.is_(None))
    return stmt.where(and_(*[x for x in w if x is not None]))


def _order(sort: list[dict] | None) -> list[tuple[Any, bool, str]]:
    sort = sort or [{"col": "created_at", "dir": "desc"}]
    out = []
    for s_ in sort:
        c = SORT.get(s_["col"])
        if c is None:
            raise AppError("VALIDATION_ERROR", f"Cannot sort by {s_['col']}")
        out.append((c, s_.get("dir", "asc") == "desc", s_["col"]))
    return out


def _keyset(order: list, last: list) -> Any:
    cols = [(c, d) for c, d, _ in order] + [(P.id, order[0][1])]
    conds = []
    for i, (c, desc) in enumerate(cols):
        v = last[i]
        if v is None:
            continue
        if c in (P.amount, P.base_amount):
            v = Decimal(str(v))
        eq = [cols[j][0] == (Decimal(str(last[j])) if cols[j][0] in (P.amount, P.base_amount) else last[j]) for j in range(i) if last[j] is not None]
        conds.append(and_(*eq, (c < v) if desc else (c > v)))
    return or_(*conds) if conds else None


def payment_dict(p: Payment, names: dict[str, str], my_actions: dict | None = None) -> dict:
    d = {c.key: conv(getattr(p, c.key)) for c in P.__table__.columns if c.key not in ("one_time_payee_json", "behaviour_json", "attachments_json", "format_error_json", "risk_factors_json")}
    d["created_by_name"] = names.get(p.created_by)
    d["approved_by_name"] = names.get(p.approved_by) if p.approved_by else None
    d["type_label"] = next((n["type_label"] for n in R.PAYMENT_TREE if n["rail"] == p.rail and n["payment_type"] == p.payment_type), p.payment_type)
    d["subtype_label"] = next((n["subtype_label"] for n in R.PAYMENT_TREE if n["rail"] == p.rail and n["payment_type"] == p.payment_type and n["payment_subtype"] == p.payment_subtype), p.payment_subtype)
    d["approvals"] = f"{p.approvals_done}/{p.approvals_required}"
    d["format_error"] = (p.format_error_json or {}).get("errors", [])[:1]
    d["intermediary"] = (p.behaviour_json or {}).get("intermediary")
    if my_actions is not None:
        d["actions"] = my_actions.get(p.id, [])
    return d


async def search(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    f = body.get("filters") or {}
    if body.get("tab"):
        f = {**f, "tab": body["tab"]}
    limit = min(max(int(body.get("limit", 100)), 1), 500)
    order = _order(body.get("sort"))
    cur = dec_cursor(body.get("cursor"))
    stmt = await apply_filters(s, ctx, select(P), f)
    if cur and cur.get("last"):
        k = _keyset(order, cur["last"])
        if k is not None:
            stmt = stmt.where(k)
    ob = [(c.desc() if d else c.asc()) for c, d, _ in order] + [P.id.desc() if order[0][1] else P.id.asc()]
    rows = list((await s.scalars(stmt.order_by(*ob).limit(limit + 1))).all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    from app.models.identity import User

    names = {u.id: u.display_name for u in (await s.scalars(select(User).where(User.company_id.in_(ctx.company_ids)))).all()}
    mine = await _mine_ids(s, ctx) if any(r.status == "PENDING_APPROVAL" for r in rows) else set()
    actions = {r.id: available_actions(r, ctx, mine) for r in rows}
    out: dict[str, Any] = {"items": [payment_dict(r, names, actions) for r in rows], "limit": limit}
    if has_more and rows:
        t = rows[-1]
        out["next_cursor"] = enc_cursor({"last": [conv(getattr(t, name)) for _, _, name in order] + [t.id]})
    else:
        out["next_cursor"] = None
    if body.get("with_total"):
        out["total"] = (await s.scalar(await apply_filters(s, ctx, select(func.count()).select_from(P), f))) or 0
    return out


def available_actions(p: Payment, ctx: Ctx, mine: set[str]) -> list[str]:
    """Actions by entitlement and status (PAY-07)."""
    acts = ["view"]
    perm = next((n["permission"] for n in R.PAYMENT_TREE if n["rail"] == p.rail and n["payment_type"] == p.payment_type), "payments.wire")
    has = lambda a: ctx.has(f"{perm}.{a}")  # noqa: E731
    st = p.status
    if st in ("DRAFT", "FORMAT_REJECTED", "REJECTED_BY_APPROVER", "EXPIRED") and has("edit"):
        acts.append("edit")
    if st == "DRAFT" and has("initiate"):
        acts += ["submit", "delete"]
    if st == "FORMAT_REJECTED" and has("edit"):
        acts.append("repair")
    if st == "EXPIRED" and has("initiate"):
        acts.append("redate")
    if has("initiate"):
        acts.append("copy")
    if st == "PENDING_APPROVAL" and p.id in mine:
        acts += ["approve", "reject"]
    if st == "PENDING_RELEASE" and has("release"):
        acts.append("release")
    if st in ("DRAFT", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED", "ON_HOLD", "FORMAT_REJECTED") and (has("cancel") or p.created_by == ctx.user_id):
        acts.append("cancel")
    if p.rail in ("wire_domestic", "wire_intl", "instant") and st in ("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED") and ctx.has("payments.recall"):
        acts.append("recall")
    if p.rail == "ach_credit" and st == "COMPLETED" and ctx.has("payments.reverse.initiate"):
        acts.append("reverse")
    if st == "COMPLETED":
        acts.append("advice")
    return acts


async def tab_counts(s: AsyncSession, ctx: Ctx) -> dict:
    out = {}
    base = await apply_filters(s, ctx, select(P.status, func.count()).group_by(P.status), {})
    by = dict((await s.execute(base)).all())
    for tab, sts in TABS.items():
        out[tab] = sum(by.values()) if sts is None else sum(by.get(x, 0) for x in sts)
    mine = await _mine_ids(s, ctx)
    out["pending_mine"] = len(mine)
    out["pending_others"] = max(0, by.get("PENDING_APPROVAL", 0) - len(mine))
    return out


GROUP_COLS = {"status": P.status, "value_date": P.value_date, "debit_account": P.debit_account_id, "payee": P.payee_name, "batch": P.batch_id, "rail": P.rail,
              "payment_type": P.payment_type, "sec_code": P.sec_code, "entry_mode": P.entry_mode, "currency": P.currency, "created_by": P.created_by}


async def totals(s: AsyncSession, ctx: Ctx, body: dict) -> dict:
    f = body.get("filters") or {}
    if body.get("tab"):
        f = {**f, "tab": body["tab"]}
    base = type_coerce(P.base_amount, BigInteger)
    row = (await s.execute(await apply_filters(s, ctx, select(func.count(), func.sum(base), func.sum(type_coerce(P.fee_amount, BigInteger))).select_from(P), f))).one()
    out: dict[str, Any] = {"count": row[0] or 0, "base_total": from_minor(row[1]) or Decimal(0), "fee_total": from_minor(row[2]) or Decimal(0)}
    gb = body.get("group_by")
    if gb == "tree":  # grouped by rail -> type -> sub-type with counts and totals
        st = await apply_filters(s, ctx, select(P.rail, P.payment_type, P.payment_subtype, func.count(), func.sum(base)).group_by(P.rail, P.payment_type, P.payment_subtype), f)
        rails: dict[str, dict] = {}
        for rail, ptype, sub, n, tot in (await s.execute(st)).all():
            r = rails.setdefault(rail, {"key": rail, "label": dict(R.RAILS).get(rail, rail), "count": 0, "base_total": Decimal(0), "types": {}})
            t = r["types"].setdefault(ptype, {"key": ptype, "label": next((x["type_label"] for x in R.PAYMENT_TREE if x["rail"] == rail and x["payment_type"] == ptype), ptype), "count": 0,
                                              "base_total": Decimal(0), "subtypes": []})
            v = from_minor(tot) or Decimal(0)
            r["count"] += n
            r["base_total"] += v
            t["count"] += n
            t["base_total"] += v
            t["subtypes"].append({"key": sub, "label": next((x["subtype_label"] for x in R.PAYMENT_TREE if x["rail"] == rail and x["payment_type"] == ptype and x["payment_subtype"] == sub), sub), "count": n, "base_total": v})
        out["tree"] = [{**r, "types": list(r["types"].values())} for r in rails.values()]
    elif gb in GROUP_COLS:
        col = GROUP_COLS[gb]
        st = await apply_filters(s, ctx, select(col, func.count(), func.sum(base)).group_by(col), f)
        rows = [{"key": k, "count": n, "base_total": from_minor(tot) or Decimal(0)} for k, n, tot in (await s.execute(st)).all()]
        rows.sort(key=lambda r: str(r["key"]) if gb in ("value_date",) else -r["base_total"], reverse=(gb == "value_date"))
        if gb == "debit_account":
            names = dict((await s.execute(select(Account.id, func.coalesce(Account.nickname, Account.account_number_last4)).where(Account.id.in_([r["key"] for r in rows if r["key"]])))).all())
            for r in rows:
                r["label"] = names.get(r["key"], r["key"])
        out["groups"] = rows
    elif gb == "approval_queue":
        reqs = (await s.scalars(await apply_filters(s, ctx, select(ApprovalRequest).join(P, and_(P.id == ApprovalRequest.object_id)).where(ApprovalRequest.status == "pending", ApprovalRequest.object_type == "payment"), f)
                                if False else select(ApprovalRequest).where(ApprovalRequest.company_id.in_(ctx.company_ids), ApprovalRequest.object_type == "payment", ApprovalRequest.status == "pending"))).all()
        by: dict[str, dict] = defaultdict(lambda: {"count": 0, "amount": Decimal(0), "items": []})
        for r in reqs:
            lv = r.levels_json[r.current_level]["name"] if r.levels_json and r.current_level < len(r.levels_json) else "Level 1"
            by[lv]["count"] += 1
            by[lv]["amount"] += r.amount or Decimal(0)
            by[lv]["items"].append({"request_id": r.id, "object_id": r.object_id, "summary": r.summary})
        out["queue"] = [{"level": k, **v} for k, v in by.items()]
    elif gb == "cutoff":  # items due before each rail's cut-off today, with countdown
        today = clock.today().isoformat()
        pend = await apply_filters(s, ctx, select(P.rail, P.same_day_ach, P.currency, func.count(), func.sum(base)).where(P.value_date <= today, P.effective_date <= today,
                                   P.status.in_(("DRAFT", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED", "ON_HOLD"))).group_by(P.rail, P.same_day_ach, P.currency), f)
        items = []
        for rail, sd, ccy, n, tot in (await s.execute(pend)).all():
            key = "ach_same_day" if (sd and rail.startswith("ach")) else ("ach" if rail.startswith("ach") else rail)
            items.append({"rail": rail, "same_day": bool(sd), "count": n, "base_total": from_minor(tot) or Decimal(0), "cutoff": calendars.cutoff_status(key, currency=ccy)})
        out["cutoff"] = items
    elif gb == "charts":
        gran = body.get("granularity", "day")
        key = {"day": func.substr(P.created_at, 1, 10), "month": func.substr(P.created_at, 1, 7), "week": func.strftime("%Y-W%W", P.created_at)}[gran]
        st = await apply_filters(s, ctx, select(key, P.rail, func.count(), func.sum(base)).group_by(key, P.rail).order_by(key), f)
        out["volume"] = [{"period": k, "rail": r, "count": n, "base_total": from_minor(tot) or Decimal(0)} for k, r, n, tot in (await s.execute(st)).all()]
        rt = await apply_filters(s, ctx, select(P.sec_code, P.status, func.count()).where(P.rail.in_(("ach_credit", "ach_debit")), P.sec_code.is_not(None)).group_by(P.sec_code, P.status), f)
        agg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for sec, status, n in (await s.execute(rt)).all():
            agg[sec][0] += n
            agg[sec][1] += n if status == "RETURNED" else 0
        out["return_rates"] = [{"sec_code": k, "total": v[0], "returned": v[1], "rate": round(v[1] / v[0] * 100, 2) if v[0] else 0} for k, v in agg.items()]
    elif gb:
        raise AppError("VALIDATION_ERROR", f"Cannot group by {gb}")
    return conv(out)


_ = (timedelta, PayeeAccount)
