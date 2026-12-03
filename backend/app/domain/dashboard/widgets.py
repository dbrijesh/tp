"""Widget data handlers (DASH-03): 22 widgets, each driven by its own settings (accounts/groups, date range, currency, chart/table)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, func, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.http import conv
from app.core.types import from_minor, utcnow
from app.domain.accounts import service as asvc
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, AccountGroupMember, BalanceSnapshot, Transaction
from app.models.comms import Alert, Bulletin, Course, Lesson, LessonProgress, MessageThread, ServiceRequest
from app.models.fraud import FraudCase
from app.models.ops import Card, CardProgram, CardTransaction, Loan, PPException
from app.models.payments import Payment, RecurringSeries
from app.simulators.fx import rates

Handler = Callable[[AsyncSession, Ctx, dict], Awaitable[dict]]
WIDGETS: dict[str, tuple[str | None, Handler]] = {}  # type -> (permission, handler)


def widget(name: str, perm: str | None = None):  # noqa: ANN201
    def deco(fn: Handler) -> Handler:
        WIDGETS[name] = (perm, fn)
        return fn

    return deco


def _scope_filters(settings: dict) -> dict:
    f: dict = {"statuses": ["open"]}
    for k in ("account_ids", "group_ids", "legal_entity_ids", "currencies", "banks", "account_types", "book_ids"):
        if settings.get(k):
            f[k] = settings[k]
    if settings.get("currency"):
        f["currencies"] = [settings["currency"]]
    if settings.get("group_id"):
        f["group_ids"] = [settings["group_id"]]
    return f


async def _scope_ids(s: AsyncSession, ctx: Ctx, settings: dict) -> list[str]:
    q = asvc.base_query(ctx, _scope_filters(settings)).with_only_columns(Account.id)
    return list((await s.scalars(q)).all())


def _m(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


@widget("cash_position", "accounts.view")
async def cash_position(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    tot = await asvc.totals(s, ctx, _scope_filters(st))
    ids = await _scope_ids(s, ctx, st)
    prior = Decimal(0)
    if ids:
        rows = (await s.execute(select(Account.currency, func.sum(type_coerce(AccountBalance.closing_ledger, BigInteger))).join(Account, Account.id == AccountBalance.account_id)
                                .where(AccountBalance.account_id.in_(ids)).group_by(Account.currency))).all()
        for ccy, tot_m in rows:
            prior += rates.convert(from_minor(tot_m) or Decimal(0), ccy, "USD")
    cur = Decimal(tot["base_current_ledger"])
    return {**tot, "prior_day_base_ledger": _m(prior), "change_since_close": _m(cur - prior), "account_count": tot["count"]}


@widget("balances_by_group", "accounts.view")
async def balances_by_group(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    gb = st.get("group_by", "legal_entity")
    res = await asvc.search(s, ctx, {"filters": _scope_filters(st), "group_by": gb, "limit": 2000, "include_items": False})
    return {"group_by": gb, "groups": [{"label": g["label"], "count": g["count"], "base_current_ledger": g["base_current_ledger"], "base_current_available": g["base_current_available"],
                                        "by_currency": g["by_currency"]} for g in res["groups"][:int(st.get("top_n", 12))]], "totals": res["totals"]}


@widget("account_list", "accounts.view")
async def account_list(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    res = await asvc.search(s, ctx, {"filters": _scope_filters(st), "sort_by": st.get("sort_by", "base_current_available"), "sort_dir": "desc", "limit": int(st.get("top_n", 10))})
    return {"items": res["items"], "total": res["total"]}


async def _hourly(s: AsyncSession, ids: list[str], day: str) -> dict[int, Decimal]:
    rows = (await s.execute(select(func.substr(Transaction.posted_at, 12, 2), Transaction.dc, Transaction.currency, func.sum(type_coerce(Transaction.amount, BigInteger)))
                            .where(Transaction.account_id.in_(ids), Transaction.posted_date == day, Transaction.status.in_(("posted", "float", "returned")))
                            .group_by(func.substr(Transaction.posted_at, 12, 2), Transaction.dc, Transaction.currency))).all()
    by_hour: dict[int, Decimal] = defaultdict(Decimal)
    for hh, dc, ccy, tot in rows:
        h = (int(hh or 12) - 4) % 24  # UTC -> bank time (EDT)
        v = rates.convert(from_minor(tot) or Decimal(0), ccy, "USD")
        by_hour[h] += v if dc == "C" else -v
    return by_hour


@widget("intraday_trend", "accounts.view")
async def intraday_trend(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    ids = await _scope_ids(s, ctx, st)
    today = clock.today()
    last_week = today - timedelta(days=7)
    cur_h, lw_h = await _hourly(s, ids, today.isoformat()), await _hourly(s, ids, last_week.isoformat())
    now_h = clock.bank_now().hour
    opening = (await asvc.totals(s, ctx, {**_scope_filters(st)}))
    base_open = Decimal(opening["base_current_ledger"]) - sum(cur_h.values(), Decimal(0))
    pts, c1, c2 = [], base_open, base_open
    for h in range(24):
        c1 += cur_h.get(h, Decimal(0))
        c2 += lw_h.get(h, Decimal(0))
        pts.append({"hour": h, "today": _m(c1) if h <= now_h else None, "last_week": _m(c2)})
    return {"points": pts, "opening_base": _m(base_open), "today": today.isoformat(), "last_week": last_week.isoformat()}


@widget("balance_history", "accounts.view")
async def balance_history(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    days = int(st.get("days", 90))
    ids = await _scope_ids(s, ctx, st)
    since = (clock.today() - timedelta(days=days)).isoformat()
    if not ids:
        return {"days": days, "points": []}
    rows = (await s.execute(select(BalanceSnapshot.as_of, Account.currency, func.sum(type_coerce(BalanceSnapshot.amount, BigInteger))).join(Account, Account.id == BalanceSnapshot.account_id)
                            .where(BalanceSnapshot.account_id.in_(ids), BalanceSnapshot.balance_type_code == "015", BalanceSnapshot.as_of >= since)
                            .group_by(BalanceSnapshot.as_of, Account.currency).order_by(BalanceSnapshot.as_of))).all()
    by_day: dict[str, Decimal] = defaultdict(Decimal)
    for d, ccy, tot in rows:
        by_day[d] += rates.convert(from_minor(tot) or Decimal(0), ccy, "USD")
    return {"days": days, "points": [{"date": d, "base_ledger": _m(v)} for d, v in sorted(by_day.items())]}


@widget("cash_forecast", "liquidity.view")
async def cash_forecast(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    from app.core.errors import AppError
    from app.domain.liquidity import router as lq

    # Same numbers as Cash Studio: when the company has cash data, draw the engine's expected path so the two screens cannot disagree.
    # The old Holt-Winters forecast (USD demand accounts only, no AR/AP) stays as the fallback and for entity-filtered tiles.
    if ctx.company_id and not st.get("entity_id") and st.get("currency", "USD") == "USD":
        from app.cash import service as cash

        try:
            if await cash.has_data(s, ctx.company_id):
                b = await cash.get_base(s, ctx.company_id)
                out = cash.payload(b, "company", [], {}, horizon="13w")
                exp = out["base"]["expected"]
                return {"source": "cash_engine", "currency": out["currency"], "opening": out["kpis"]["cash_today"], "lowest": {"week": out["kpis"]["low_week_start"], "closing": out["kpis"]["low"]},
                        "weeks": [{"week": w["start"], "closing": exp[i]} for i, w in enumerate(out["weeks"]) if i < len(exp)],
                        "commentary": out["narrative"]}
        except AppError:
            pass
    try:
        return await lq.forecast(lq.ForecastQ(currency=st.get("currency", "USD"), entity_id=st.get("entity_id")), ctx, s)
    except AppError as e:
        return {"weeks": [], "note": e.message}


@widget("pending_approvals", "approvals.view")
async def pending_approvals(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    try:
        from app.domain.approvals import service as appr

        items = await appr.inbox(s, ctx, limit=int(st.get("limit", 10)))
        return {"count": items["total"], "items": items["items"]}
    except ModuleNotFoundError:
        return {"count": 0, "items": []}


@widget("payments_in_flight", "payments.view")
async def payments_in_flight(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    statuses = R.STATUS_GROUPS["in_flight"] + ["PENDING_APPROVAL", "ON_HOLD"]
    rows = (await s.execute(select(Payment.status, func.count(), func.sum(type_coerce(Payment.base_amount, BigInteger))).where(
        Payment.company_id.in_(ctx.company_ids), Payment.status.in_(statuses)).group_by(Payment.status))).all()
    return {"items": [{"status": r[0], "count": r[1], "base_total": _m(from_minor(r[2]))} for r in sorted(rows, key=lambda r: statuses.index(r[0]))], "total": sum(r[1] for r in rows)}


@widget("upcoming_payments", "payments.view")
async def upcoming_payments(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    today = clock.today()
    horizon = (today + timedelta(days=int(st.get("days", 14)))).isoformat()
    pays = (await s.scalars(select(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status.in_(("SCHEDULED", "APPROVED", "PENDING_APPROVAL")),
                                                  Payment.value_date >= today.isoformat(), Payment.value_date <= horizon).order_by(Payment.value_date).limit(15))).all()
    ser = (await s.scalars(select(RecurringSeries).where(RecurringSeries.company_id.in_(ctx.company_ids), RecurringSeries.status == "active",
                                                         RecurringSeries.next_run_date <= horizon).order_by(RecurringSeries.next_run_date).limit(10))).all()
    return {"payments": [{"id": p.id, "reference": p.reference, "payee": p.payee_name, "amount": _m(p.amount), "currency": p.currency, "value_date": p.value_date,
                          "status": p.status, "rail": p.rail} for p in pays],
            "recurring": [{"id": r.id, "name": r.name, "next_run_date": r.next_run_date, "kind": r.kind} for r in ser]}


@widget("pospay_exceptions", "pospay.view")
async def pospay_exceptions(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    today = clock.today().isoformat()
    rows = (await s.scalars(select(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open").order_by(PPException.decision_cutoff_at).limit(10))).all()
    total = await s.scalar(select(func.count()).select_from(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open"))
    cut = calendars.cutoff_status("positive_pay_decision")
    return {"count": total or 0, "cutoff": cut, "date": today, "items": [{"id": e.id, "kind": e.kind, "amount": _m(e.amount), "check_number": e.check_number, "payee_name": e.payee_name,
                                                                            "originator_name": e.originator_name, "reason_codes": e.reason_codes} for e in rows]}


@widget("fraud_alerts", "fraud.view")
async def fraud_alerts(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    cases = (await s.scalars(select(FraudCase).where(FraudCase.company_id.in_(ctx.company_ids), FraudCase.status.in_(("open", "investigating", "client_contacted"))).limit(10))).all()
    held = await s.scalar(select(func.count()).select_from(Payment).where(Payment.company_id.in_(ctx.company_ids), Payment.status == "ON_HOLD"))
    return {"open_cases": [{"id": c.id, "number": c.case_number, "type": c.type, "severity": c.severity, "status": c.status} for c in cases], "held_payments": held or 0}


@widget("recent_alerts", "alerts.view")
async def recent_alerts(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    rows = (await s.scalars(select(Alert).where(Alert.user_id == ctx.user_id, Alert.archived_at.is_(None)).order_by(Alert.created_at.desc()).limit(int(st.get("limit", 8))))).all()
    unread = await s.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None), Alert.archived_at.is_(None)))
    return {"unread": unread or 0, "items": [{"id": a.id, "title": a.title, "severity": a.severity, "created_at": a.created_at.isoformat(), "link": a.link, "read": a.read_at is not None,
                                              "type": a.type_code} for a in rows]}


@widget("messages", "messages.view")
async def messages(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    unread = (await s.scalars(select(MessageThread).where(MessageThread.company_id.in_(ctx.company_ids), MessageThread.unread_client.is_(True), MessageThread.archived.is_(False))
                              .order_by(MessageThread.last_message_at.desc()).limit(6))).all()
    n_unread = await s.scalar(select(func.count()).select_from(MessageThread).where(MessageThread.company_id.in_(ctx.company_ids), MessageThread.unread_client.is_(True)))
    open_sr = await s.scalar(select(func.count()).select_from(ServiceRequest).where(ServiceRequest.company_id.in_(ctx.company_ids), ServiceRequest.status.notin_(("resolved", "closed"))))
    return {"unread": n_unread or 0, "open_requests": open_sr or 0, "items": [{"id": t.id, "subject": t.subject, "status": t.status, "at": t.last_message_at.isoformat()} for t in unread]}


@widget("cda_presentment", "accounts.view")
async def cda_presentment(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    f = {"account_subtypes": ["cda"], "statuses": ["open"]}
    res = await asvc.search(s, ctx, {"filters": f, "limit": 50, "balance_columns": ["current_available", "cda_first_presentment", "cda_second_presentment", "cda_total_presentment", "cda_funding_requirement"]})
    tot: dict[str, Decimal] = defaultdict(Decimal)
    for it in res["items"]:
        for k in ("cda_first_presentment", "cda_second_presentment", "cda_total_presentment", "cda_funding_requirement"):
            tot[k] += rates.convert(Decimal(it["balances"][k] or 0), it["currency"], "USD")
    return {"totals": {k: _m(v) for k, v in tot.items()}, "items": sorted(res["items"], key=lambda i: -Decimal(i["balances"]["cda_funding_requirement"] or 0))[:8]}


@widget("loan_summary", "loans.view")
async def loan_summary(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    rows = (await s.scalars(select(Loan).where(Loan.company_id.in_(ctx.company_ids), Loan.status == "active"))).all()
    out = sum((l.principal for l in rows if l.loan_type != "lc"), Decimal(0))
    avail = sum((l.available_credit or Decimal(0) for l in rows if l.loan_type == "revolver"), Decimal(0))
    nxt = sorted([l for l in rows if l.next_due_date], key=lambda l: l.next_due_date)[:4]
    return {"outstanding": _m(out), "available_credit": _m(avail), "count": len(rows), "next_payments": [{"id": l.id, "name": l.name, "due": l.next_due_date, "amount": _m(l.next_due_amount)} for l in nxt]}


@widget("fx_watchlist", "fx.view")
async def fx_watchlist(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    pairs = st.get("pairs") or ctx.setting("fx_watchlist", ["EUR/USD", "GBP/USD", "USD/INR", "USD/JPY", "USD/SGD"])
    out = []
    for p in pairs:
        base, quote = p.split("/")
        ccy = base if quote == "USD" else quote
        chg = rates.change_pct(ccy) * (1 if quote == "USD" else -1)
        out.append({"pair": p, "rate": format(rates.rate(base, quote), "f"), "change_pct": round(chg, 3)})
    return {"items": out, "as_of": clock.now().isoformat()}


@widget("cutoff_clock")
async def cutoff_clock(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    rails = ["book", "ach_same_day", "ach", "wire_domestic", "wire_intl", "instant", "check", "positive_pay_decision"]
    out = []
    for r in rails:
        info = calendars.cutoff_for(r)
        out.append({**calendars.cutoff_status(r), "label": (info.label if info else r), "rail": r})
    return {"items": out, "bank_time": clock.bank_now().isoformat(), "business_date": clock.today().isoformat()}


QUICK = [("new_transfer", "New transfer", "/transfers/new", "transfers.internal.initiate"), ("new_wire", "New wire", "/payments/new?rail=wire_domestic", "payments.wire.initiate"),
         ("new_ach", "ACH from template", "/payments/templates", "payments.ach.initiate"), ("upload_file", "Upload file", "/integration/files", "files.upload"),
         ("stop_payment", "Stop payment", "/checks/stops", "stop.initiate"), ("decision", "Decision exceptions", "/positive-pay/exceptions", "pospay.decision"),
         ("new_message", "New message", "/messages/new", "messages.create"), ("import", "Import payments", "/payments/import", "payments.import"),
         ("new_intl", "International wire", "/payments/new?rail=wire_intl", "payments.intl.initiate"), ("fx_quote", "FX quote", "/fx", "fx.quote")]


@widget("quick_actions")
async def quick_actions(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    wanted = st.get("tiles")
    items = [{"key": k, "label": l, "path": p} for k, l, p, perm in QUICK if ctx.has(perm) and (not wanted or k in wanted)]
    return {"items": items, "available": [{"key": k, "label": l} for k, l, _p, perm in QUICK if ctx.has(perm)]}


@widget("bulletins")
async def bulletins(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    now = utcnow()
    rows = (await s.scalars(select(Bulletin).where(Bulletin.start_at <= now).order_by(Bulletin.start_at.desc()).limit(20))).all()
    out = []
    for b in rows:
        if b.end_at and b.end_at < now:
            continue
        aud = b.audience_json or {}
        if aud.get("company_ids") and ctx.company_id not in aud["company_ids"]:
            continue
        if aud.get("segments") and ctx.company and ctx.company.segment not in aud["segments"]:
            continue
        out.append({"id": b.id, "title": b.title, "priority": b.priority, "body_md": b.body_md[:240], "start_at": b.start_at.isoformat()})
    return {"items": out[:6]}


@widget("academy_next")
async def academy_next(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    done = set((await s.scalars(select(LessonProgress.lesson_id).where(LessonProgress.user_id == ctx.user_id, LessonProgress.completed_at.is_not(None)))).all())
    rows = (await s.execute(select(Lesson, Course).join(Course, Course.id == Lesson.course_id).order_by(Course.sort, Lesson.sort))).all()
    total = len(rows)
    for l, c in rows:
        if l.id not in done:
            return {"lesson": {"id": l.id, "title": l.title, "kind": l.kind, "duration_min": l.duration_min, "course": c.title, "course_id": c.id}, "completed": len(done), "total": total}
    return {"lesson": None, "completed": len(done), "total": total}


@widget("top_counterparties", "transactions.view")
async def top_counterparties(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    since = (clock.today() - timedelta(days=30)).isoformat()
    ids = await _scope_ids(s, ctx, st)
    rows = (await s.execute(select(Transaction.counterparty_name, Transaction.dc, func.sum(type_coerce(Transaction.base_amount, BigInteger)), func.count()).where(
        Transaction.account_id.in_(ids), Transaction.posted_date >= since, Transaction.status.in_(("posted", "float")), Transaction.counterparty_name.is_not(None))
        .group_by(Transaction.counterparty_name, Transaction.dc))).all() if ids else []
    out: dict[str, list] = {"payments_out": [], "receipts_in": []}
    for name, dc, tot, n in rows:
        out["payments_out" if dc == "D" else "receipts_in"].append({"name": name, "total": _m(from_minor(tot)), "count": n})
    for k in out:
        out[k].sort(key=lambda r: -Decimal(r["total"] or 0))
        out[k] = out[k][:int(st.get("top_n", 6))]
    return out


@widget("cards_spend", "cards.view")
async def cards_spend(s: AsyncSession, ctx: Ctx, st: dict) -> dict:
    progs = (await s.scalars(select(CardProgram).where(CardProgram.company_id.in_(ctx.company_ids)))).all()
    since = utcnow() - timedelta(days=30)
    by_mcc = (await s.execute(select(CardTransaction.merchant, func.sum(type_coerce(CardTransaction.amount, BigInteger)), func.count()).where(
        CardTransaction.company_id.in_(ctx.company_ids), CardTransaction.at >= since, CardTransaction.status != "declined").group_by(CardTransaction.merchant)
        .order_by(func.sum(type_coerce(CardTransaction.amount, BigInteger)).desc()).limit(6))).all()
    n_cards = await s.scalar(select(func.count()).select_from(Card).where(Card.company_id.in_(ctx.company_ids), Card.status == "active"))
    return {"programs": [{"name": p.name, "limit": _m(p.credit_limit), "spend_mtd": _m(p.spend_mtd), "statement_balance": _m(p.statement_balance)} for p in progs],
            "active_cards": n_cards or 0, "top_merchants": [{"merchant": m, "total": _m(from_minor(t)), "count": n} for m, t, n in by_mcc]}


async def data(s: AsyncSession, ctx: Ctx, wtype: str, settings: dict) -> dict:
    if wtype not in WIDGETS:
        raise AppError("NOT_FOUND", f"Unknown widget {wtype}")
    perm, fn = WIDGETS[wtype]
    if perm and not ctx.has(perm):
        raise AppError("FORBIDDEN", "You do not have access to this widget's data.", {"permission": perm})
    out = await fn(s, ctx, settings or {})
    return conv({"type": wtype, "as_of": clock.now().isoformat(), "settings": settings, **out})


_ = (AccountGroupMember, ents, Any)
