"""Report builder (RPT-04): pick a data source, columns, filters, grouping, totals and sort over a whitelisted model."""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.ops import CheckIssue
from app.models.payments import Payment
from app.models.platform import AuditEvent

D = Decimal
Col = tuple[str, str, Callable[[Any], Any] | None]  # label, kind, formatter


def _s(x):  # noqa: ANN001, ANN202
    return None if x is None else str(x)


def _m(x):  # noqa: ANN001, ANN202
    return None if x is None else format(D(x), "f")


SOURCES: dict[str, dict] = {
    "transactions": {"label": "Transactions", "perm": "transactions.view", "model": Transaction, "company": "company_id", "group_by": ["posted_date", "rail", "bai_type_code", "dc", "status", "currency", "account_id"], "amount": "amount",
                     "columns": {"posted_date": ("Posted date", "text", None), "value_date": ("Value date", "text", None), "account_id": ("Account", "text", None), "dc": ("D/C", "text", None), "amount": ("Amount", "money", _m),
                                 "currency": ("Ccy", "text", None), "bai_type_code": ("BAI2", "text", None), "rail": ("Rail", "text", None), "status": ("Status", "text", None), "description": ("Description", "text", None),
                                 "counterparty_name": ("Counterparty", "text", None), "bank_ref": ("Bank ref", "text", None), "customer_ref": ("Customer ref", "text", None), "check_number": ("Check", "text", None)}},
    "payments": {"label": "Payments", "perm": "payments.view", "model": Payment, "company": "company_id", "group_by": ["value_date", "rail", "status", "currency", "payee_name", "created_by"], "amount": "base_amount",
                 "columns": {"reference": ("Reference", "text", None), "value_date": ("Value date", "text", None), "rail": ("Rail", "text", None), "payment_type": ("Type", "text", None), "status": ("Status", "text", None),
                             "payee_name": ("Payee", "text", None), "currency": ("Ccy", "text", None), "amount": ("Amount", "money", _m), "base_amount": ("Amount (USD)", "money", _m), "fee_amount": ("Fee", "money", _m),
                             "created_by": ("Created by", "text", None), "risk_score": ("Risk score", "int", None)}},
    "balances": {"label": "Balances", "perm": "accounts.view", "model": AccountBalance, "company": "company_id", "group_by": [], "amount": "current_ledger",
                 "columns": {"account_id": ("Account", "text", None), "current_ledger": ("Current ledger", "money", _m), "current_available": ("Current available", "money", _m), "opening_ledger": ("Opening ledger", "money", _m),
                             "closing_ledger": ("Closing ledger", "money", _m), "collected": ("Collected", "money", _m), "total_float": ("Float", "money", _m), "hold_amount": ("Holds", "money", _m)}},
    "positive_pay": {"label": "Positive pay issues", "perm": "pospay.view", "model": CheckIssue, "company": "company_id", "group_by": ["status", "issue_date", "source"], "amount": "amount",
                     "columns": {"account_id": ("Account", "text", None), "check_number": ("Check", "text", None), "amount": ("Amount", "money", _m), "issue_date": ("Issue date", "text", None), "payee_name": ("Payee", "text", None),
                                 "status": ("Status", "text", None), "paid_date": ("Paid date", "text", None), "source": ("Source", "text", None)}},
    "audit": {"label": "Audit log", "perm": "admin.audit.view", "model": AuditEvent, "company": "company_id", "group_by": ["action", "actor_type", "outcome", "object_type"], "amount": None,
              "columns": {"occurred_at": ("Time", "text", _s), "actor_user_id": ("User", "text", None), "action": ("Action", "text", None), "object_type": ("Object type", "text", None), "object_id": ("Object", "text", None),
                          "outcome": ("Outcome", "text", None), "ip": ("IP", "text", None)}},
}


def _apply(stmt, model, name: str, v):  # noqa: ANN001, ANN202
    c = getattr(model, name)
    if isinstance(v, dict):
        if v.get("min") not in (None, ""):
            stmt = stmt.where(c >= D(str(v["min"])) if name in ("amount", "base_amount", "current_ledger") else c >= v["min"])
        if v.get("max") not in (None, ""):
            stmt = stmt.where(c <= D(str(v["max"])) if name in ("amount", "base_amount", "current_ledger") else c <= v["max"])
        if v.get("from"):
            stmt = stmt.where(c >= v["from"])
        if v.get("to"):
            stmt = stmt.where(c <= v["to"])
        if v.get("contains"):
            stmt = stmt.where(c.ilike(f"%{v['contains']}%"))
        return stmt
    if isinstance(v, list):
        return stmt.where(c.in_(v)) if v else stmt
    return stmt.where(c == v)


async def run(s: AsyncSession, ctx: Ctx, cfg: dict) -> dict:
    src = SOURCES.get(cfg.get("source", ""))
    if src is None:
        raise AppError("VALIDATION_ERROR", "Pick a data source.")
    ctx.need(src["perm"])
    cols = cfg.get("columns") or []
    bad = [c for c in cols if c not in src["columns"]]
    if bad or not cols:
        raise AppError("VALIDATION_ERROR", f"Unknown column {bad[0]}." if bad else "Choose at least one column.")
    model = src["model"]
    stmt = select(model).where(getattr(model, src["company"]).in_(ctx.company_ids))
    for k, v in (cfg.get("filters") or {}).items():
        if k not in src["columns"] and k not in src["group_by"]:
            raise AppError("VALIDATION_ERROR", f"You cannot filter on {k}.")
        stmt = _apply(stmt, model, k, v)
    sort = cfg.get("sort") or (cfg.get("group_by") or cols[0])
    if sort not in src["columns"] and sort not in src["group_by"]:
        raise AppError("VALIDATION_ERROR", f"You cannot sort by {sort}.")
    c = getattr(model, sort)
    stmt = stmt.order_by(c.desc() if cfg.get("sort_dir") == "desc" else c.asc())
    gb = cfg.get("group_by")
    if gb and gb not in src["group_by"]:
        raise AppError("VALIDATION_ERROR", f"You cannot group by {gb}.")
    rows = (await s.scalars(stmt.limit(min(int(cfg.get("limit", 2000)), 20000)))).all()
    out = []
    for r in rows:
        out.append({k: (src["columns"][k][2](getattr(r, k)) if src["columns"][k][2] else getattr(r, k)) for k in dict.fromkeys([*cols, *([gb] if gb else [])])})
    columns = [{"key": k, "label": src["columns"][k][0], "kind": src["columns"][k][1]} for k in cols]
    amt = src["amount"]
    totals: dict = {"count": len(out)}
    if cfg.get("totals", True) and amt:
        totals[amt] = format(sum((D(str(getattr(r, amt) or 0)) * (-1 if getattr(r, "dc", "C") == "D" and amt == "amount" else 1) for r in rows), D(0)), "f")
    if gb:
        groups: dict[Any, dict] = {}
        for r in rows:
            k = getattr(r, gb)
            g = groups.setdefault(k, {"key": k, "count": 0, "amount": D(0)})
            g["count"] += 1
            if amt:
                g["amount"] += D(str(getattr(r, amt) or 0)) * (-1 if getattr(r, "dc", "C") == "D" and amt == "amount" else 1)
        return {"columns": [{"key": "key", "label": src["columns"].get(gb, (gb,))[0], "kind": "text"}, {"key": "count", "label": "Items", "kind": "int"}] + ([{"key": "amount", "label": "Total", "kind": "money"}] if amt else []),
                "rows": [{"key": str(k), "count": g["count"], **({"amount": format(g["amount"], "f")} if amt else {})} for k, g in sorted(groups.items(), key=lambda x: str(x[0]))], "totals": totals, "grouped_by": gb}
    _ = Account
    return {"columns": columns, "rows": out, "totals": totals, "truncated": len(rows) >= int(cfg.get("limit", 2000))}
