"""Standard report library (RPT-03): every report has a summary and a detailed variant. Each handler returns
{columns:[{key,label,kind}], rows:[...], totals:{...}} and run_report() wraps it with the RPT-08 header (generated-at, filters, as-of, user)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.entitlements import LimitDef, LimitUsage, Role, RolePermission, UserRole
from app.models.identity import LegalEntity, User
from app.models.ops import ApprovalRequest, CheckIssue, LoanSchedule, LockboxBatch, PPException, StopPayment, SweepExecution
from app.models.ops import Loan
from app.models.payments import FxDeal, Payment
from app.models.platform import AuditEvent

D = Decimal
Handler = Callable[[AsyncSession, Ctx, dict, str], Awaitable[dict]]
LIBRARY: dict[str, dict] = {}


def report(key: str, label: str, perm: str, description: str):  # noqa: ANN201
    def deco(fn: Handler) -> Handler:
        LIBRARY[key] = {"key": key, "label": label, "perm": perm, "description": description, "fn": fn}
        return fn
    return deco


def col(key: str, label: str, kind: str = "text") -> dict:
    return {"key": key, "label": label, "kind": kind}


def money(v: Any) -> str:
    return format(D(v or 0), "f")


def _dates(p: dict, default_days: int = 30) -> tuple[str, str]:
    to = p.get("date_to") or clock.today().isoformat()
    fr = p.get("date_from") or (date.fromisoformat(to) - timedelta(days=default_days)).isoformat()
    if fr > to:
        raise AppError("VALIDATION_ERROR", "The start date must be on or before the end date.")
    return fr, to


def _group(rows: list[dict], keys: list[str], sums: list[str], counts: str = "count") -> list[dict]:
    g: dict[tuple, dict] = {}
    for r in rows:
        k = tuple(r.get(x) for x in keys)
        e = g.setdefault(k, {**{x: r.get(x) for x in keys}, counts: 0, **{s: D(0) for s in sums}})
        e[counts] += 1
        for s in sums:
            e[s] += D(str(r.get(s) or 0))
    return [{**v, **{s: money(v[s]) for s in sums}} for v in sorted(g.values(), key=lambda x: tuple(str(x.get(k) or "") for k in keys))]


def _tot(rows: list[dict], sums: list[str]) -> dict:
    return {"count": len(rows), **{s: money(sum((D(str(r.get(s) or 0)) for r in rows), D(0))) for s in sums}}


async def _acct_ids(s: AsyncSession, ctx: Ctx, p: dict) -> list[str]:
    stmt = select(Account.id).where(Account.company_id.in_(ctx.company_ids), Account.is_external.is_(False))
    if p.get("account_ids"):
        stmt = stmt.where(Account.id.in_(p["account_ids"]))
    return list((await s.scalars(stmt)).all())


@report("balance_summary", "Balance summary", "accounts.view", "Current day, prior day or a date range of balances by account.")
async def balance_summary(s, ctx, p, variant):  # noqa: ANN001, ANN201
    rows = (await s.execute(select(Account, AccountBalance, LegalEntity.name).join(AccountBalance, AccountBalance.account_id == Account.id).join(LegalEntity, LegalEntity.id == Account.legal_entity_id).where(
        Account.company_id.in_(ctx.company_ids), Account.is_external.is_(False), Account.status == "open").order_by(LegalEntity.name, Account.nickname))).all()
    mode = p.get("as_of", "current")
    data = [{"entity": e, "account": a.nickname or a.account_number_last4, "currency": a.currency, "type": a.account_subtype, "ledger": b.current_ledger if mode == "current" else b.closing_ledger,
             "available": b.current_available if mode == "current" else b.closing_available, "collected": b.collected, "float": b.total_float, "base_ledger": b.base_current_ledger} for a, b, e in rows]
    if variant == "summary":
        g = _group([{**r, "ledger": r["base_ledger"]} for r in data], ["entity"], ["ledger"], "accounts")
        return {"columns": [col("entity", "Legal entity"), col("accounts", "Accounts", "int"), col("ledger", "Ledger (USD)", "money")], "rows": g, "totals": _tot(data and [{**r, "ledger": r["base_ledger"]} for r in data], ["ledger"])}
    out = [{**r, **{k: money(r[k]) for k in ("ledger", "available", "collected", "float", "base_ledger")}} for r in data]
    return {"columns": [col("entity", "Legal entity"), col("account", "Account"), col("type", "Type"), col("currency", "Ccy"), col("ledger", "Ledger", "money"), col("available", "Available", "money"), col("collected", "Collected", "money"),
                        col("float", "Float", "money"), col("base_ledger", "Ledger (USD)", "money")], "rows": out, "totals": _tot(data, ["base_ledger"])}


@report("transaction_detail", "Transaction detail", "transactions.view", "Transactions by date range with BAI2 type, counterparty and references.")
async def transaction_detail(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p, 7)
    ids = await _acct_ids(s, ctx, p)
    signed = Transaction.amount
    stmt = select(Transaction).where(Transaction.account_id.in_(ids), Transaction.posted_date >= fr, Transaction.posted_date <= to, Transaction.status == "posted")
    if p.get("rails"):
        stmt = stmt.where(Transaction.rail.in_(p["rails"]))
    rows = (await s.scalars(stmt.order_by(Transaction.posted_date, Transaction.account_id).limit(20000))).all()
    _ = signed
    data = [{"date": t.posted_date, "account_id": t.account_id, "rail": t.rail, "bai": t.bai_type_code, "dc": t.dc, "amount": t.amount if t.dc == "C" else -t.amount, "description": t.description, "counterparty": t.counterparty_name,
             "bank_ref": t.bank_ref} for t in rows]
    if variant == "summary":
        g = _group(data, ["rail", "dc"], ["amount"])
        return {"columns": [col("rail", "Rail"), col("dc", "D/C"), col("count", "Items", "int"), col("amount", "Net amount", "money")], "rows": g, "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("date", "Date"), col("rail", "Rail"), col("bai", "BAI2"), col("dc", "D/C"), col("amount", "Amount", "money"), col("description", "Description"), col("counterparty", "Counterparty"), col("bank_ref", "Bank ref")],
            "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to], "truncated": len(rows) >= 20000}


@report("cash_position", "Cash position", "liquidity.view", "Opening available, expected flows and projected closing per account.")
async def cash_position_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    from app.domain.liquidity import router as lq

    r = await lq.cash_position("account", None, p.get("currency"), None, ctx, s)
    rows = [row for g in r["groups"] for row in g["rows"]]
    if variant == "summary":
        return {"columns": [col("currency", "Ccy"), col("accounts", "Accounts", "int"), col("projected_closing", "Projected closing", "money")],
                "rows": [{"currency": c, "accounts": n, "projected_closing": money(t)} for c, n, t in _by_ccy(rows)], "totals": {"count": len(rows)}}
    return {"columns": [col("account", "Account"), col("currency", "Ccy"), col("opening_available", "Opening", "money"), col("expected_receipts", "Receipts", "money"), col("expected_disbursements", "Disbursements", "money"),
                        col("manual_adjustments", "Adjustments", "money"), col("projected_closing", "Projected closing", "money"), col("target_balance", "Target", "money"), col("surplus_deficit", "Surplus / deficit", "money")],
            "rows": [{k: ("" if v is None else v) for k, v in row.items()} for row in rows], "totals": {"count": len(rows)}}


def _by_ccy(rows: list[dict]) -> list[tuple[str, int, D]]:
    g: dict[str, list] = defaultdict(lambda: [0, D(0)])
    for r in rows:
        g[r["currency"]][0] += 1
        g[r["currency"]][1] += D(str(r["projected_closing"]))
    return [(c, v[0], v[1]) for c, v in sorted(g.items())]


@report("payment_activity", "Payment activity", "payments.view", "Payments by rail, status and user.")
async def payment_activity(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p)
    rows = (await s.execute(select(Payment, User.display_name).join(User, User.id == Payment.created_by, isouter=True).where(Payment.company_id.in_(ctx.company_ids), Payment.value_date >= fr, Payment.value_date <= to,
                                                                                                                         Payment.status != "DELETED").order_by(Payment.value_date).limit(20000))).all()
    data = [{"reference": x.reference, "date": x.value_date, "rail": x.rail, "status": x.status, "user": u or "", "payee": x.payee_name, "currency": x.currency, "amount": x.base_amount or x.amount} for x, u in rows]
    if variant == "summary":
        return {"columns": [col("rail", "Rail"), col("status", "Status"), col("count", "Payments", "int"), col("amount", "Amount (USD)", "money")], "rows": _group(data, ["rail", "status"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("reference", "Reference"), col("date", "Value date"), col("rail", "Rail"), col("status", "Status"), col("user", "User"), col("payee", "Payee"), col("currency", "Ccy"), col("amount", "Amount (USD)", "money")],
            "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


@report("pending_approvals", "Pending approvals", "approvals.view", "Items waiting for approval and how long they have waited.")
async def pending_approvals(s, ctx, p, variant):  # noqa: ANN001, ANN201
    rows = (await s.scalars(select(ApprovalRequest).where(ApprovalRequest.company_id.in_(ctx.company_ids), ApprovalRequest.status == "pending").order_by(ApprovalRequest.created_at))).all()
    now = clock.now()
    data = [{"type": r.object_type, "summary": r.summary, "amount": r.amount or D(0), "level": r.current_level + 1, "waiting_hours": int((now - r.created_at).total_seconds() // 3600)} for r in rows]
    if variant == "summary":
        return {"columns": [col("type", "Type"), col("count", "Waiting", "int"), col("amount", "Amount", "money")], "rows": _group(data, ["type"], ["amount"]), "totals": _tot(data, ["amount"])}
    return {"columns": [col("type", "Type"), col("summary", "Item"), col("amount", "Amount", "money"), col("level", "Level", "int"), col("waiting_hours", "Waiting (h)", "int")], "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"])}


@report("ach_returns_nocs", "ACH returns and NOCs", "payments.view", "Returned ACH entries and notifications of change.")
async def ach_returns(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p, 90)
    rows = (await s.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.rail.like("ach%"), Payment.value_date >= fr, Payment.value_date <= to, (Payment.return_code.is_not(None)) | (Payment.noc_code.is_not(None))))).all()
    data = [{"reference": x.reference, "date": x.value_date, "kind": "Return" if x.return_code else "NOC", "code": x.return_code or x.noc_code, "payee": x.payee_name, "amount": x.amount} for x in rows]
    if variant == "summary":
        return {"columns": [col("kind", "Kind"), col("code", "Code"), col("count", "Items", "int"), col("amount", "Amount", "money")], "rows": _group(data, ["kind", "code"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("reference", "Reference"), col("date", "Date"), col("kind", "Kind"), col("code", "Code"), col("payee", "Payee"), col("amount", "Amount", "money")], "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


@report("wire_activity", "Wire activity with gpi status", "payments.view", "Domestic and international wires with UETR and tracking status.")
async def wire_activity(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p)
    rows = (await s.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.rail.in_(("wire_domestic", "wire_intl")), Payment.value_date >= fr, Payment.value_date <= to, Payment.status != "DELETED"))).all()
    data = [{"reference": x.reference, "date": x.value_date, "rail": x.rail, "status": x.status, "uetr": x.uetr or "", "payee": x.payee_name, "currency": x.currency, "amount": x.amount} for x in rows]
    if variant == "summary":
        return {"columns": [col("rail", "Rail"), col("status", "gpi / status"), col("count", "Wires", "int"), col("amount", "Amount", "money")], "rows": _group(data, ["rail", "status"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("reference", "Reference"), col("date", "Date"), col("rail", "Rail"), col("status", "Status"), col("uetr", "UETR"), col("payee", "Payee"), col("currency", "Ccy"), col("amount", "Amount", "money")],
            "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


@report("positive_pay", "Positive pay", "pospay.view", "Issued, paid, outstanding checks and exception decisions.")
async def positive_pay_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    issues = (await s.execute(select(CheckIssue.status, func.count(), func.coalesce(func.sum(CheckIssue.amount), 0)).where(CheckIssue.company_id.in_(ctx.company_ids)).group_by(CheckIssue.status))).all()
    exc = (await s.execute(select(PPException.status, PPException.kind, func.count()).where(PPException.company_id.in_(ctx.company_ids)).group_by(PPException.status, PPException.kind))).all()
    if variant == "summary":
        rows = [{"section": "Issued checks", "label": st, "count": n, "amount": money(a)} for st, n, a in issues] + [{"section": "Exceptions", "label": f"{k} {st}", "count": n, "amount": ""} for st, k, n in exc]
        return {"columns": [col("section", "Section"), col("label", "Status"), col("count", "Items", "int"), col("amount", "Amount", "money")], "rows": rows, "totals": {"count": sum(r["count"] for r in rows)}}
    ex = (await s.scalars(select(PPException).where(PPException.company_id.in_(ctx.company_ids)).order_by(PPException.exception_date.desc()).limit(2000))).all()
    return {"columns": [col("date", "Date"), col("kind", "Kind"), col("check_number", "Check"), col("amount", "Amount", "money"), col("reasons", "Reasons"), col("status", "Decision"), col("decided_at", "Decided at")],
            "rows": [{"date": e.exception_date, "kind": e.kind, "check_number": e.check_number or "", "amount": money(e.amount), "reasons": ", ".join(e.reason_codes), "status": e.status, "decided_at": e.decision_at.isoformat() if e.decision_at else ""} for e in ex],
            "totals": {"count": len(ex)}}


@report("stop_payments", "Stop payments", "stop.view", "Active, expired and cancelled stop payments.")
async def stop_payments_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    rows = (await s.scalars(select(StopPayment).where(StopPayment.company_id.in_(ctx.company_ids)).order_by(StopPayment.created_at.desc()))).all()
    data = [{"check": f"{x.check_from}-{x.check_to}" if x.check_to else x.check_from, "amount": x.amount or D(0), "reason": x.reason, "status": x.status, "expires": x.expires_at, "fee": x.fee} for x in rows]
    if variant == "summary":
        return {"columns": [col("status", "Status"), col("count", "Stops", "int"), col("fee", "Fees", "money")], "rows": _group(data, ["status"], ["fee"]), "totals": _tot(data, ["fee"])}
    return {"columns": [col("check", "Check(s)"), col("amount", "Amount", "money"), col("reason", "Reason"), col("status", "Status"), col("expires", "Expires"), col("fee", "Fee", "money")], "rows": [{**r, "amount": money(r["amount"]), "fee": money(r["fee"])} for r in data], "totals": _tot(data, ["fee"])}


@report("lockbox_deposits", "Lockbox deposits", "lockbox.view", "Daily lockbox batches, items and exceptions.")
async def lockbox_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p)
    rows = (await s.scalars(select(LockboxBatch).where(LockboxBatch.company_id.in_(ctx.company_ids), LockboxBatch.batch_date >= fr, LockboxBatch.batch_date <= to).order_by(LockboxBatch.batch_date))).all()
    data = [{"date": b.batch_date, "lockbox": b.lockbox_number, "batch": b.batch_number, "items": b.item_count, "exceptions": b.exception_count, "total": b.total} for b in rows]
    if variant == "summary":
        g = _group(data, ["date"], ["total", "items", "exceptions"], "batches")
        return {"columns": [col("date", "Date"), col("batches", "Batches", "int"), col("items", "Items", "int"), col("exceptions", "Exceptions", "int"), col("total", "Total", "money")], "rows": g, "totals": _tot(data, ["total"]), "period": [fr, to]}
    return {"columns": [col("date", "Date"), col("lockbox", "Lockbox"), col("batch", "Batch"), col("items", "Items", "int"), col("exceptions", "Exceptions", "int"), col("total", "Total", "money")], "rows": [{**r, "total": money(r["total"])} for r in data],
            "totals": _tot(data, ["total"]), "period": [fr, to]}


@report("sweep_activity", "Sweep activity and intercompany", "liquidity.view", "Sweeps executed and net intercompany positions.")
async def sweep_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p)
    rows = (await s.scalars(select(SweepExecution).where(SweepExecution.company_id.in_(ctx.company_ids), SweepExecution.business_date >= fr, SweepExecution.business_date <= to).order_by(SweepExecution.business_date))).all()
    accts = {a.id: a for a in (await s.scalars(select(Account).where(Account.id.in_({r.from_account_id for r in rows} | {r.to_account_id for r in rows})))).all()} if rows else {}
    nm = lambda i: (accts[i].nickname or accts[i].account_number_last4) if i in accts else i  # noqa: E731
    data = [{"date": r.business_date, "from": nm(r.from_account_id), "to": nm(r.to_account_id), "currency": r.currency, "amount": r.amount, "status": r.status} for r in rows]
    if variant == "summary":
        return {"columns": [col("date", "Date"), col("count", "Sweeps", "int"), col("amount", "Moved", "money")], "rows": _group(data, ["date"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("date", "Date"), col("from", "From"), col("to", "To"), col("currency", "Ccy"), col("amount", "Amount", "money"), col("status", "Status")], "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


@report("loan_summary", "Loan summary", "loans.view", "Principal, availability, rate and next payment per facility.")
async def loan_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    rows = (await s.scalars(select(Loan).where(Loan.company_id.in_(ctx.company_ids), Loan.status == "active"))).all()
    data = [{"name": l.name, "type": l.loan_type, "principal": l.principal, "available": l.available_credit or D(0), "rate": l.rate, "maturity": l.maturity_date, "next_due": l.next_due_date or "", "next_amount": l.next_due_amount or D(0)} for l in rows]
    if variant == "summary":
        return {"columns": [col("type", "Type"), col("count", "Facilities", "int"), col("principal", "Principal", "money"), col("available", "Available", "money")], "rows": _group(data, ["type"], ["principal", "available"]), "totals": _tot(data, ["principal", "available"])}
    return {"columns": [col("name", "Facility"), col("type", "Type"), col("principal", "Principal", "money"), col("available", "Available", "money"), col("rate", "Rate"), col("maturity", "Maturity"), col("next_due", "Next due"), col("next_amount", "Next payment", "money")],
            "rows": [{**r, "principal": money(r["principal"]), "available": money(r["available"]), "next_amount": money(r["next_amount"]), "rate": f"{float(r['rate']) * 100:.2f}%" if r["rate"] < 1 else str(r["rate"])} for r in data], "totals": _tot(data, ["principal", "available"])}


@report("fees_analysis", "Fees and account analysis", "accounts.view", "Bank fees charged by account and type.")
async def fees_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p, 90)
    ids = await _acct_ids(s, ctx, p)
    rows = (await s.scalars(select(Transaction).where(Transaction.account_id.in_(ids), Transaction.rail == "fee", Transaction.posted_date >= fr, Transaction.posted_date <= to))).all()
    data = [{"date": t.posted_date, "account_id": t.account_id, "service": t.description.split(" ")[0] if t.description else "FEE", "description": t.description, "amount": t.amount} for t in rows]
    if variant == "summary":
        return {"columns": [col("service", "Service"), col("count", "Charges", "int"), col("amount", "Fees", "money")], "rows": _group(data, ["service"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("date", "Date"), col("service", "Service"), col("description", "Description"), col("amount", "Fee", "money")], "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


@report("entitlements_matrix", "User entitlements matrix", "admin.users.view", "Who can do what: users by role and permission count.")
async def entitlements_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    users = (await s.scalars(select(User).where(User.company_id.in_(ctx.company_ids)).order_by(User.display_name))).all()
    roles = {r.id: r.name for r in (await s.scalars(select(Role))).all()}
    ur: dict[str, list[str]] = defaultdict(list)
    for u, r in (await s.execute(select(UserRole.user_id, UserRole.role_id))).all():
        ur[u].append(roles.get(r, r))
    pc = dict((await s.execute(select(UserRole.user_id, func.count(RolePermission.permission_code)).join(RolePermission, RolePermission.role_id == UserRole.role_id).group_by(UserRole.user_id))).all())
    data = [{"user": u.display_name, "login": u.login_id, "status": u.status, "roles": ", ".join(sorted(ur.get(u.id, []))), "permissions": pc.get(u.id, 0)} for u in users]
    if variant == "summary":
        g: dict[str, int] = defaultdict(int)
        for d in data:
            for r in (d["roles"].split(", ") if d["roles"] else ["(no role)"]):
                g[r] += 1
        return {"columns": [col("role", "Role"), col("users", "Users", "int")], "rows": [{"role": k, "users": v} for k, v in sorted(g.items())], "totals": {"count": len(data)}}
    return {"columns": [col("user", "User"), col("login", "Login"), col("status", "Status"), col("roles", "Roles"), col("permissions", "Permissions", "int")], "rows": data, "totals": {"count": len(data)}}


@report("user_activity", "User activity / audit", "admin.audit.view", "Audit events by user and action.")
async def activity_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    from datetime import datetime

    fr, to = _dates(p, 7)
    rows = (await s.execute(select(AuditEvent, User.display_name).join(User, User.id == AuditEvent.actor_user_id, isouter=True).where(AuditEvent.company_id.in_(ctx.company_ids), AuditEvent.occurred_at >= datetime.fromisoformat(fr),
                                                                                                                                       AuditEvent.occurred_at < datetime.fromisoformat(to) + timedelta(days=1)).order_by(AuditEvent.seq.desc()).limit(10000))).all()
    data = [{"at": e.occurred_at.isoformat(timespec="seconds"), "user": n or e.actor_type, "action": e.action, "object": f"{e.object_type or ''} {e.object_id or ''}".strip(), "outcome": e.outcome, "ip": e.ip or ""} for e, n in rows]
    if variant == "summary":
        return {"columns": [col("user", "User"), col("action", "Action"), col("count", "Events", "int")], "rows": _group(data, ["user", "action"], []), "totals": {"count": len(data)}, "period": [fr, to]}
    return {"columns": [col("at", "Time"), col("user", "User"), col("action", "Action"), col("object", "Object"), col("outcome", "Outcome"), col("ip", "IP")], "rows": data, "totals": {"count": len(data)}, "period": [fr, to]}


@report("limit_utilisation", "Limit utilisation", "admin.limits.view", "Limits and how much is used today.")
async def limit_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    defs = (await s.scalars(select(LimitDef).where(LimitDef.company_id.in_(ctx.company_ids)))).all()
    pk = f"D:{clock.today().isoformat()}"
    used = {u.limit_def_id: u.used_amount for u in (await s.scalars(select(LimitUsage).where(LimitUsage.period_key == pk))).all()}
    data = []
    for l in defs:
        u = used.get(l.id, D(0))
        data.append({"scope": l.scope, "rail": l.rail, "per_txn": l.per_txn or D(0), "daily": l.daily or D(0), "used_today": u, "utilisation": f"{float(u / l.daily * 100):.0f}%" if l.daily else ""})
    if variant == "summary":
        return {"columns": [col("scope", "Scope"), col("count", "Limits", "int"), col("used_today", "Used today", "money")], "rows": _group(data, ["scope"], ["used_today"]), "totals": _tot(data, ["used_today"])}
    return {"columns": [col("scope", "Scope"), col("rail", "Rail"), col("per_txn", "Per transaction", "money"), col("daily", "Daily", "money"), col("used_today", "Used today", "money"), col("utilisation", "Used")],
            "rows": [{**r, **{k: money(r[k]) for k in ("per_txn", "daily", "used_today")}} for r in data], "totals": _tot(data, ["used_today"])}


@report("fx_deals", "FX deals", "fx.view", "Spot and forward deals with utilisation.")
async def fx_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    rows = (await s.scalars(select(FxDeal).where(FxDeal.company_id.in_(ctx.company_ids)).order_by(FxDeal.value_date))).all()
    data = [{"reference": d.deal_reference, "pair": d.pair, "tenor": d.tenor, "value_date": d.value_date, "rate": d.rate, "buy": d.buy_amount, "sell": d.sell_amount, "status": d.status, "utilised": d.utilised_amount} for d in rows]
    if variant == "summary":
        return {"columns": [col("pair", "Pair"), col("status", "Status"), col("count", "Deals", "int"), col("buy", "Bought", "money")], "rows": _group(data, ["pair", "status"], ["buy"]), "totals": _tot(data, ["buy"])}
    return {"columns": [col("reference", "Deal"), col("pair", "Pair"), col("tenor", "Tenor"), col("value_date", "Value date"), col("rate", "Rate"), col("buy", "Buy", "money"), col("sell", "Sell", "money"), col("status", "Status"), col("utilised", "Utilised", "money")],
            "rows": [{**r, **{k: money(r[k]) for k in ("buy", "sell", "utilised")}, "rate": str(r["rate"])} for r in data], "totals": _tot(data, ["buy"])}


@report("fraud_holds", "Fraud holds and outcomes", "fraud.view", "Payments held for fraud or compliance review and what happened.")
async def fraud_report(s, ctx, p, variant):  # noqa: ANN001, ANN201
    fr, to = _dates(p, 90)
    rows = (await s.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.hold_type.in_(("fraud", "sanctions", "callback")), Payment.value_date >= fr, Payment.value_date <= to))).all()
    data = [{"reference": x.reference, "date": x.value_date, "hold": x.hold_type, "score": x.risk_score or 0, "outcome": x.status, "payee": x.payee_name, "amount": x.amount} for x in rows]
    if variant == "summary":
        return {"columns": [col("hold", "Hold type"), col("outcome", "Outcome"), col("count", "Payments", "int"), col("amount", "Amount", "money")], "rows": _group(data, ["hold", "outcome"], ["amount"]), "totals": _tot(data, ["amount"]), "period": [fr, to]}
    return {"columns": [col("reference", "Reference"), col("date", "Date"), col("hold", "Hold"), col("score", "Score", "int"), col("outcome", "Outcome"), col("payee", "Payee"), col("amount", "Amount", "money")],
            "rows": [{**r, "amount": money(r["amount"])} for r in data], "totals": _tot(data, ["amount"]), "period": [fr, to]}


async def run_report(s: AsyncSession, ctx: Ctx, key: str, variant: str = "summary", params: dict | None = None) -> dict:
    """Run a library report and add the RPT-08 header."""
    r = LIBRARY.get(key)
    if r is None:
        raise AppError("NOT_FOUND", "Unknown report.")
    if variant not in ("summary", "detailed"):
        raise AppError("VALIDATION_ERROR", "Variant must be summary or detailed.")
    ctx.need(r["perm"])
    params = params or {}
    res = await r["fn"](s, ctx, params, variant)
    res["header"] = {"report": r["label"], "variant": variant, "generated_at": clock.now().isoformat(timespec="seconds"), "filters": params, "data_as_of": clock.today().isoformat(), "user": ctx.user.display_name, "company": ctx.company.name if ctx.company else None}
    return res


_ = LoanSchedule
