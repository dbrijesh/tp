"""Collectors (CP-04..18): read the company's data as it was known on the as-of date and turn it into engine inputs.

Live mode reads today's sources. Backtest mode (ACC-03) uses only what existed before the as-of date: open items issued before it, timing profiles fitted on
items paid before it, plan items created before it, history before it, and the committed (L1) items that actually happened (they were scheduled in advance).
Opening balances for a past date are reconstructed from today's balances minus the cash ledger since then, so every snapshot reconciles."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import asyncio
import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cash import catalog
from app.cash.engine import baseline, timing
from app.cash.engine.core import Flow, Inputs, Pattern
from app.models.accounts import Account, AccountBalance
from app.models.cash import CashActual, CashBaselineModel, CashBuffer, CashOpenItem, CashPlanItem, CashSettings
from app.models.identity import LegalEntity
from app.models.ops import CheckIssue, Loan, LoanSchedule
from app.models.payments import FxDeal, Payment, RecurringSeries
from app.simulators.fx import SEED_MID

DEFAULT_SETTINGS = {"comfort_bps": 1500, "paths": 2000, "interactive_paths": 500, "range_pct": 80, "reporting_currency": "USD", "balance_basis": "available",
                    "fx_vol": {"EUR": 0.08, "GBP": 0.09, "JPY": 0.10}, "pending_slip_bps": 1000,
                    "cash_types": ["demand_deposit", "structured", "foreign_currency", "savings_investment"], "exclude_subtypes": ["cda", "zba_sub", "payroll", "disbursement"]}
LIVE_PAYMENT = ("SCHEDULED", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "AWAITING_TRANSMISSION", "SCREENING", "VALIDATING", "ON_HOLD")
PENDING = ("PENDING_APPROVAL", "PENDING_RELEASE", "ON_HOLD", "SCREENING")
PAYMENT_CATEGORY = {"payroll": "payroll", "tax": "corporate_tax", "tax_wire": "corporate_tax", "child_support": "payroll", "loan": "debt_principal", "fx_wire": "fx_settlements",
                    "issued_check": "supplier_payments"}
INTERNAL = ("book_transfer", "internal_transfer")
L3_MIN_ROWS = 20


def cents(v: Decimal | float | int | None) -> int:
    return int((Decimal(v or 0) * 100).quantize(Decimal(1)))


@dataclass
class Meta:
    """Display data the engine does not need: names stay here and never reach a model prompt."""
    names: dict[str, str] = field(default_factory=dict)            # counterparty ref -> name
    entities: dict[str, str] = field(default_factory=dict)         # entity id -> name
    accounts: dict[str, dict] = field(default_factory=dict)        # account id -> {label, entity, currency, cell}
    cell_names: dict[str, str] = field(default_factory=dict)
    master_cell: str = ""
    buffers: list[dict] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    facility: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)                    # freshness and counts per source (CUI-06)
    profiles: dict = field(default_factory=dict)                   # ref -> timing profile summary
    model_versions: dict = field(default_factory=dict)


async def settings_for(s: AsyncSession, company_id: str) -> dict:
    row = await s.scalar(select(CashSettings).where(CashSettings.company_id == company_id))
    return {**DEFAULT_SETTINGS, **(row.settings_json if row else {})}


async def load(s: AsyncSession, company_id: str, as_of: date, horizon: int, mode: str = "live", today: date | None = None, refit: bool = False,
               baseline_origins: int = 4) -> tuple[Inputs, Meta]:
    today = today or as_of
    meta = Meta()
    st = await settings_for(s, company_id)
    meta.settings = st
    meta.names.update(st.get("counterparty_names") or {})
    end = as_of + timedelta(days=horizon)
    cutoff = datetime.combine(as_of, time(23, 59, 59), tzinfo=timezone.utc)   # "known by the end of the as-of date"
    # ---- accounts, cells, opening balances (CP-04) ------------------------------------------------------------------------------------------------
    ents = dict((await s.execute(select(LegalEntity.id, LegalEntity.name).where(LegalEntity.company_id == company_id))).all())
    meta.entities = ents
    rows = (await s.execute(select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id == company_id, Account.is_external.is_(False), Account.status == "open", Account.account_type.in_(st["cash_types"]),
        Account.account_subtype.notin_(st["exclude_subtypes"])))).all()
    cells: dict[str, str] = {}
    opening: dict[str, int] = defaultdict(int)
    basis = {"available": "current_available", "ledger": "current_ledger", "collected": "collected"}.get(st.get("balance_basis", "available"), "current_available")
    for a, b in rows:
        cell = f"{a.legal_entity_id}|{a.currency}"
        cells[cell] = a.currency
        opening[cell] += cents(getattr(b, basis))
        meta.accounts[a.id] = {"label": a.nickname or f"{a.account_subtype.replace('_', ' ').title()} ••{a.account_number_last4}", "entity": a.legal_entity_id, "currency": a.currency, "cell": cell}
        meta.cell_names[cell] = f"{ents.get(a.legal_entity_id, 'Entity')} · {a.currency}"
    master = st.get("master_account_id")
    meta.master_cell = meta.accounts[master]["cell"] if master in meta.accounts else (max(cells, key=lambda c: opening[c]) if cells else "")

    def cell_of(account_id: str | None, entity_id: str | None = None, ccy: str | None = None) -> str:
        if account_id and account_id in meta.accounts:
            return meta.accounts[account_id]["cell"]
        if entity_id and ccy and f"{entity_id}|{ccy}" in cells:
            return f"{entity_id}|{ccy}"
        return meta.master_cell

    if mode == "backtest":
        since = (await s.execute(select(CashActual.account_id, CashActual.entity_id, CashActual.currency, CashActual.amount).where(
            CashActual.company_id == company_id, CashActual.date >= as_of.isoformat(), CashActual.date < today.isoformat()))).all()
        for acc, ent, ccy, amt in since:
            opening[cell_of(acc, ent, ccy)] -= cents(amt)
    flows: list[Flow] = []
    # ---- L1 committed -------------------------------------------------------------------------------------------------------------------------------------
    # committed items come from their schedules in both modes, so a backtest flow and a live flow share a key ("what changed" matches them)
    flows += await _payments(s, company_id, as_of, end, st, cell_of, meta, cutoff if mode == "backtest" else None)
    flows += await _series(s, company_id, as_of, end, cell_of, meta, backtest=mode == "backtest")
    flows += await _loans(s, company_id, as_of, end, meta, include_paid=mode == "backtest")
    flows += await _fx(s, company_id, as_of, end, cells, meta)
    # ---- L2 expected: open items with timing distributions ----------------------------------------------------------------------------------------------------
    items = (await s.scalars(select(CashOpenItem).where(CashOpenItem.company_id == company_id, CashOpenItem.issue_date < as_of.isoformat()))).all()
    for kind in ("ar", "ap"):
        hist = [{"ref": i.counterparty_ref, "segment": i.segment, "due_date": i.due_date, "paid_date": i.paid_date, "status": i.status} for i in items if i.kind == kind]
        profiles = timing.fit_profiles(hist, as_of)
        if kind == "ar":
            from app.models.cash import CashTimingProfile

            q_ov = select(CashTimingProfile).where(CashTimingProfile.company_id == company_id, CashTimingProfile.kind == "ar", CashTimingProfile.override_json.is_not(None))
            for ov in (await s.scalars(q_ov)).all():
                at = ov.override_json.get("at")
                p = profiles.get(ov.counterparty_ref)
                if p is None or (mode == "backtest" and (not at or at[:10] > as_of.isoformat())):
                    continue
                shift = int(round(float(ov.override_json["mean_days"]) - p.mean))       # move the learned shape so its mean is the override
                profiles[ov.counterparty_ref] = timing.Profile(p.ref, p.offsets + shift, p.weights, p.pay_prob_90d, p.n, "override", p.segment)
            meta.profiles = {k: {"mean_days": round(p.mean, 1), "n": p.n, "basis": p.basis, "pay_prob_90d": round(p.pay_prob_90d, 3), "segment": p.segment} for k, p in profiles.items()}
        n_open = 0
        for it in items:
            if it.kind != kind:
                continue
            is_open = (it.status == "open") if mode == "live" else (it.status != "written_off" and (it.paid_date is None or it.paid_date >= as_of.isoformat()))
            if not is_open:
                continue
            n_open += 1
            meta.names[it.counterparty_ref] = it.counterparty_name
            sign = 1 if kind == "ar" else -1
            due_off = (date.fromisoformat(it.due_date) - as_of).days
            prof = profiles.get(it.counterparty_ref)
            override = it.expected_date and (mode == "live" or (it.expected_set_at and it.expected_set_at <= cutoff))
            if override:
                d0 = (date.fromisoformat(it.expected_date) - as_of).days
                days, w, overdue = np.array([d0 - 1, d0, d0 + 1, d0 + 3]), np.array([0.15, 0.6, 0.15, 0.1]), False
                prob = prof.pay_prob_90d if prof else 0.98
            elif prof is None:
                days, w, overdue, prob = np.array([max(due_off, 1)]), np.array([1.0]), due_off < 0, 0.95
            else:
                days, w, overdue = timing.conditional(prof, date.fromisoformat(it.due_date), as_of)
                prob = prof.pay_prob_90d * (0.85 if overdue else 1.0)
            if override or prof is None:
                days, w = _business_days(as_of, days, w)
            base = int(days[np.argmax(w)])
            flows.append(Flow(key=f"{kind}:{it.ref}", cell=cell_of(it.account_id, it.entity_id, it.currency), currency=it.currency, day=base, amount=sign * cents(it.amount),
                              category=it.category, layer="L2", certainty="expected", prob=float(min(prob, 1.0)), offsets=tuple(int(x - base) for x in days), weights=tuple(float(x) for x in w),
                              deferrable=bool(it.deferrable) and kind == "ap", latest=(date.fromisoformat(it.latest_date) - as_of).days if it.latest_date else None,
                              counterparty=it.counterparty_ref, segment=it.segment, label=f"{'Invoice' if kind == 'ar' else 'Bill'} {it.ref}", source_type=kind, source_ref=it.ref,
                              entity_id=it.entity_id, account_id=it.account_id, overdue=bool(overdue), discount_bps=it.discount_bps or 0,
                              tags=("override",) if override else ()))
        meta.sources[kind] = {"open": n_open, "latest_issue": max((i.issue_date for i in items if i.kind == kind), default=None)}
    if mode == "live":
        flows += await _checks(s, company_id, as_of, cell_of, meta)
    # ---- L4 plan items ------------------------------------------------------------------------------------------------------------------------------------------
    q = select(CashPlanItem).where(CashPlanItem.company_id == company_id, CashPlanItem.status == "active", CashPlanItem.date >= as_of.isoformat(), CashPlanItem.date < end.isoformat())
    if mode == "backtest":
        q = q.where(CashPlanItem.created_at <= cutoff)
    for p in (await s.scalars(q)).all():
        sign = 1 if p.direction == "in" else -1
        flows.append(Flow(key=f"plan:{p.id}", cell=cell_of(p.account_id, p.entity_id, p.currency), currency=p.currency, day=(date.fromisoformat(p.date) - as_of).days,
                          amount=sign * cents(p.amount), category=p.category, layer="L4", certainty="planned", prob=p.probability_bps / 10000, deferrable=p.deferrable,
                          latest=(date.fromisoformat(p.latest_date) - as_of).days if p.latest_date else None, label=p.description, source_type="plan", source_ref=p.id,
                          entity_id=p.entity_id, account_id=p.account_id, penalty_bps=p.defer_penalty_bps or 0))
    # ---- L3 patterns and invoice run rates -------------------------------------------------------------------------------------------------------------------------------
    patterns = await _patterns(s, company_id, as_of, horizon, cell_of, mode, refit, meta, baseline_origins)
    patterns += _runrates(items, as_of, horizon, meta.master_cell, mode)
    # ---- buffers, facilities, rates ---------------------------------------------------------------------------------------------------------------------------------
    bufs = (await s.scalars(select(CashBuffer).where(CashBuffer.company_id == company_id))).all()
    meta.buffers = [{"scope_type": b.scope_type, "scope_id": b.scope_id, "kind": b.kind, "amount": cents(b.amount), "currency": b.currency, "label": b.label, "source": b.source} for b in bufs]
    buf = next((b["amount"] for b in meta.buffers if b["scope_type"] == "company" and b["kind"] == "buffer"), 0)
    loans = (await s.scalars(select(Loan).where(Loan.company_id == company_id, Loan.status == "active"))).all()
    rev = next((ln for ln in loans if ln.loan_type == "revolver"), None)
    meta.facility = {"id": rev.id if rev else None, "name": rev.name if rev else None, "undrawn": cents(rev.available_credit) if rev else 0,
                     "rate_bps": int(Decimal(rev.rate) * 10000) if rev else 610, "limit": cents(rev.credit_limit) if rev else 0}
    floating = sum(cents(ln.principal) for ln in loans if ln.loan_type in ("term", "revolver") and "SOFR" in (ln.rate_index or ""))
    vol = {**DEFAULT_SETTINGS["fx_vol"], **st.get("fx_vol", {})}
    inp = Inputs(as_of=as_of, horizon=horizon, cells=cells, opening=dict(opening), flows=[f for f in flows if f.cell in cells], patterns=patterns, fx_spot=dict(SEED_MID),
                 fx_vol=vol, buffer=buf, facility_undrawn=meta.facility["undrawn"], facility_rate_bps=meta.facility["rate_bps"], floating_debt=floating,
                 deposits=sum(v for c, v in opening.items() if cells[c] == "USD"))
    meta.model_versions = {"baseline": baseline.VERSION, "timing": "empirical-1.0", "engine": "cash-engine-1.0"}
    return inp, meta


def _business_days(as_of: date, days: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """CP-27: a payment cannot land on a weekend; move that weight to the Monday."""
    out: dict[int, float] = defaultdict(float)
    for d, x in zip(days, w):
        d = int(d)
        wd = (as_of + timedelta(days=d)).weekday()
        if wd >= 5:
            d += 7 - wd
        out[d] += float(x)
    ks = np.array(sorted(out))
    ws = np.array([out[k] for k in ks])
    return ks, ws / ws.sum()


async def _payments(s, company_id, as_of, end, st, cell_of, meta, cutoff=None) -> list[Flow]:  # noqa: ANN001
    q = select(Payment).where(Payment.company_id == company_id, Payment.value_date >= as_of.isoformat(), Payment.value_date < end.isoformat())
    if cutoff is None:
        q = q.where(Payment.status.in_(LIVE_PAYMENT))
    else:   # backtest: what was already scheduled then and later went out (recurring ones come from their series)
        q = q.where(Payment.created_at <= cutoff, Payment.recurring_series_id.is_(None), Payment.status.notin_(("CANCELLED", "DELETED", "DRAFT", "EXPIRED", "REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "RECALLED", "RETURNED", "REVERSED", "FORMAT_REJECTED")))
    rows = (await s.scalars(q)).all()
    out = []
    slip = st.get("pending_slip_bps", 1000) / 10000
    for p in rows:
        if p.debit_account_id not in meta.accounts:
            continue
        d = (date.fromisoformat(p.value_date) - as_of).days
        ccy = p.debit_currency or p.currency
        amt = cents(p.debit_amount if p.debit_amount is not None else p.amount)
        cat = PAYMENT_CATEGORY.get(p.payment_type or "", "supplier_payments")
        pending = p.status in PENDING
        lbl = f"{(p.payee_name or 'Payment')[:60]} ({p.reference})"
        out.append(Flow(key=f"payment:{p.id}", cell=cell_of(p.debit_account_id), currency=ccy, day=d, amount=-amt, category=cat, layer="L1",
                        certainty="committed", prob=0.97 if pending else 1.0, slip_prob=slip if pending else 0.0, label=lbl, source_type="payment", source_ref=p.reference,
                        account_id=p.debit_account_id, tags=("pending",) if pending else ()))
        if p.payment_type in INTERNAL and p.credit_account_id in meta.accounts:          # own-account transfer: the other leg comes in
            out.append(Flow(key=f"payment:{p.id}:in", cell=cell_of(p.credit_account_id), currency=p.currency, day=d, amount=cents(p.amount), category="intercompany_in",
                            layer="L1", certainty="committed", label=lbl, source_type="payment", source_ref=p.reference, account_id=p.credit_account_id))
    meta.sources["payments"] = {"scheduled": len(out)}
    return out


async def _series(s, company_id, as_of, end, cell_of, meta, backtest: bool = False) -> list[Flow]:  # noqa: ANN001
    """CP-05/06: expand active series across the horizon; skip any date that already has a generated payment (counted by _payments, CP-17)."""
    from app.domain.payments.templates_router import occurrences

    out = []
    series = (await s.scalars(select(RecurringSeries).where(RecurringSeries.company_id == company_id, RecurringSeries.status == "active"))).all()
    generated = set() if backtest else set((await s.execute(select(Payment.recurring_series_id, Payment.value_date).where(
        Payment.company_id == company_id, Payment.recurring_series_id.is_not(None), Payment.value_date >= as_of.isoformat(),
        Payment.status.notin_(("CANCELLED", "DELETED", "REJECTED_BY_APPROVER", "EXPIRED"))))).all())
    for r in series:
        pl = r.template_payload_json or {}
        try:
            amt = cents(Decimal(str(pl.get("amount", "0"))))
        except Exception:  # noqa: BLE001
            continue
        if amt <= 0:
            continue
        cat = pl.get("_cash_category") or ("payroll" if "payroll" in (r.name or "").lower() else "supplier_payments")
        try:
            dates = occurrences(r.schedule_json, r.end_rule_json or {"type": "never"}, as_of, end - timedelta(days=1), already=0 if backtest else (r.generated_count or 0))
        except Exception:  # noqa: BLE001  (a malformed schedule is skipped, not fatal)
            continue
        for d in dates:
            if (r.id, d.isoformat()) in generated:
                continue
            out.append(Flow(key=f"series:{r.id}:{d.isoformat()}", cell=cell_of(pl.get("debit_account_id")), currency=pl.get("currency", "USD"), day=(d - as_of).days, amount=-amt,
                            category=cat, layer="L1", certainty="committed", label=r.name or "Recurring payment", source_type="series", source_ref=r.id,
                            account_id=pl.get("debit_account_id")))
    meta.sources["series"] = {"active": len(series), "occurrences": len(out)}
    return out


async def _loans(s, company_id, as_of, end, meta, include_paid: bool = False) -> list[Flow]:  # noqa: ANN001
    """CP-07: principal and interest from loan schedules (a backtest also counts rows paid since, which were still due on its as-of date)."""
    q = select(LoanSchedule, Loan.name, Loan.id).join(Loan, Loan.id == LoanSchedule.loan_id).where(
        Loan.company_id == company_id, Loan.status == "active", LoanSchedule.due_date >= as_of.isoformat(), LoanSchedule.due_date < end.isoformat())
    if not include_paid:
        q = q.where(LoanSchedule.paid.is_(False))
    rows = (await s.execute(q)).all()
    out = []
    for sch, name, lid in rows:
        d = (date.fromisoformat(sch.due_date) - as_of).days
        for kind, v in (("debt_interest", sch.interest), ("debt_principal", sch.principal)):
            if v and Decimal(v) > 0:
                out.append(Flow(key=f"loan:{lid}:{sch.seq}:{kind}", cell=meta.master_cell, currency="USD", day=d, amount=-cents(v), category=kind, layer="L1", certainty="committed",
                                label=f"{name or 'Loan'} {'interest' if kind == 'debt_interest' else 'principal'}", source_type="loan", source_ref=lid))
    meta.sources["loans"] = {"payments": len(out)}
    return out


async def _fx(s, company_id, as_of, end, cells, meta) -> list[Flow]:  # noqa: ANN001
    """CP-08: deal settlements in both currencies."""
    out = []
    for dl in (await s.scalars(select(FxDeal).where(FxDeal.company_id == company_id, FxDeal.status.in_(("open", "booked", "confirmed")), FxDeal.value_date >= as_of.isoformat(),
                                                     FxDeal.value_date < end.isoformat()))).all():
        d = (date.fromisoformat(dl.value_date) - as_of).days
        for ccy, amt, sign in ((dl.buy_currency, dl.buy_amount, 1), (dl.sell_currency, dl.sell_amount, -1)):
            cell = next((c for c, cc in cells.items() if cc == ccy), meta.master_cell)
            out.append(Flow(key=f"fx:{dl.id}:{ccy}", cell=cell, currency=ccy, day=d, amount=sign * cents(amt), category="fx_settlements" if sign < 0 else "other_in", layer="L1",
                            certainty="committed", label=f"FX deal {dl.deal_reference} {ccy}", source_type="fx", source_ref=dl.deal_reference))
    meta.sources["fx"] = {"legs": len(out)}
    return out


async def _checks(s, company_id, as_of, cell_of, meta) -> list[Flow]:  # noqa: ANN001
    """CP-09: outstanding checks with a clearing curve learned per account from checks already paid."""
    out = []
    accts = list(meta.accounts)
    issued = (await s.execute(select(CheckIssue.account_id, CheckIssue.amount, CheckIssue.issue_date, CheckIssue.paid_date, CheckIssue.status, CheckIssue.check_number, CheckIssue.id).where(
        CheckIssue.company_id == company_id, CheckIssue.account_id.in_(accts), CheckIssue.issue_date >= (as_of - timedelta(days=540)).isoformat()))).all()
    by_acct: dict[str, list[dict]] = defaultdict(list)
    for a, amt, idate, pdate, status, num, cid in issued:
        by_acct[a].append({"amount": amt, "issue_date": idate, "paid_date": pdate, "status": status, "num": num, "id": cid})
    n = 0
    for a, rows in by_acct.items():
        curve = timing.clearing_curve(rows, as_of)
        for c in rows:
            if c["status"] != "outstanding" or not c["issue_date"]:
                continue
            age = (as_of - date.fromisoformat(c["issue_date"])).days
            if age > curve["stale_days"]:
                continue
            days, w = timing.check_conditional(curve, age)
            days, w = _business_days(as_of, days, w)
            base = int(days[np.argmax(w)])
            out.append(Flow(key=f"check:{c['id']}", cell=cell_of(a), currency=meta.accounts[a]["currency"], day=base, amount=-cents(c["amount"]), category="supplier_payments", layer="L2",
                            certainty="expected", offsets=tuple(int(x - base) for x in days), weights=tuple(float(x) for x in w), label=f"Check {c['num']}", source_type="check",
                            source_ref=c["num"], account_id=a))
            n += 1
    meta.sources["checks"] = {"outstanding": n}
    return out


async def _patterns(s, company_id, as_of, horizon, cell_of, mode, refit, meta, origins) -> list[Pattern]:  # noqa: ANN001
    """CP-16/17/28: one ensemble per cell and L3 category, fitted only on L3-tagged history before the as-of date.
    Live fits are cached in baseline_model for the day; backtests fit on the history they would have had."""
    since = as_of - timedelta(days=730)
    rows = (await s.execute(select(CashActual.date, CashActual.amount, CashActual.account_id, CashActual.entity_id, CashActual.currency, CashActual.category).where(
        CashActual.company_id == company_id, CashActual.layer == "L3", CashActual.date >= since.isoformat(), CashActual.date < as_of.isoformat()))).all()
    n_days = (as_of - since).days
    series: dict[tuple[str, str], np.ndarray] = {}
    count: dict[tuple[str, str], int] = defaultdict(int)
    for d, amt, acc, ent, ccy, cat in rows:
        k = (cell_of(acc, ent, ccy), cat)
        if k not in series:
            series[k] = np.zeros(n_days)
        series[k][(date.fromisoformat(d) - since).days] += cents(amt)
        count[k] += 1
    cached = {}
    if mode == "live" and not refit:
        for m in (await s.scalars(select(CashBaselineModel).where(CashBaselineModel.company_id == company_id))).all():
            e = m.ensemble_json or {}
            age = (as_of - date.fromisoformat(e["as_of"])).days if e.get("as_of") else 99
            if 0 <= age <= 7 and e.get("horizon", 0) >= horizon + age:          # BJ-27 fits weekly; a fit is reused for up to 7 days, shifted to today
                cached[(e.get("cell"), m.category)] = {**e, "forecast": e["forecast"][age:]}
    out = []
    names = catalog.category_names()
    fitted = {}
    for k, hist in series.items():
        if count[k] < L3_MIN_ROWS:
            continue
        cell, cat = k
        if k in cached:
            e = cached[k]
            mean, blocks = np.asarray(e["forecast"][:horizon], dtype=float), np.asarray(e["blocks"], dtype=float).reshape(-1, 7)
        else:
            res = await asyncio.to_thread(baseline.fit, hist, since, horizon + (14 if mode == "live" else 0), origins=origins)
            mean, blocks = res["forecast"][:horizon], res["blocks"]
            fitted[k] = res
        out.append(Pattern(cell=cell, category=cat, mean=mean, blocks=blocks, label=f"{names.get(cat, cat)} (pattern)", source="baseline"))
    if mode == "live" and fitted:
        await _store_fits(s, company_id, as_of, horizon + 14, fitted)
    meta.sources["patterns"] = {"series": len(out), "history_rows": len(rows), "refit": len(fitted)}
    return out


async def _store_fits(s, company_id, as_of, horizon, fitted) -> None:  # noqa: ANN001
    from sqlalchemy import delete

    from app.core.types import uuid7

    await s.execute(delete(CashBaselineModel).where(CashBaselineModel.company_id == company_id, CashBaselineModel.category.in_([k[1] for k in fitted])))
    for (cell, cat), res in fitted.items():
        ent, ccy = cell.split("|")
        s.add(CashBaselineModel(id=uuid7(), company_id=company_id, entity_id=ent, currency=ccy, category=cat, backtest_wape_bps=int(10000 * min([v for v in (res["wape"] or {}).values() if v is not None] or [0.0])),
                                ensemble_json={"as_of": as_of.isoformat(), "horizon": horizon, "cell": cell, "weights": res["weights"], "wape": res["wape"], "members": res["members"],
                                               "forecast": [round(float(x), 2) for x in res["forecast"]], "blocks": [round(float(x), 2) for x in np.asarray(res["blocks"]).ravel()],
                                               "version": res["version"]}))


def _runrates(items: list[CashOpenItem], as_of: date, horizon: int, cell: str, mode: str) -> list[Pattern]:
    """Receipts and payments from invoices and bills not yet issued: the last 13 weeks' issuance rate (in USD), spread by the observed delay from issue to payment.
    Without this the later weeks would only contain today's open items and receipts would appear to dry up."""
    out = []
    lo = as_of - timedelta(days=91)
    for kind, cat in (("ar", "customer_receipts"), ("ap", "supplier_payments")):
        weekly = np.zeros(13)
        lags = []
        for it in items:
            if it.kind != kind:
                continue
            iss = date.fromisoformat(it.issue_date)
            usd = float(it.amount) * SEED_MID.get(it.currency, 1.0)
            if lo <= iss < as_of:
                weekly[min(12, (iss - lo).days // 7)] += usd
            if it.paid_date and it.paid_date < as_of.isoformat() and iss >= as_of - timedelta(days=365):
                lags.append((date.fromisoformat(it.paid_date) - iss).days)
        if not lags or weekly.sum() <= 0:
            continue
        per_bday = weekly.mean() / 5 * 100                                   # cents per business day
        cv = float(weekly.std() / weekly.mean()) if weekly.mean() else 0.0
        lag_hist = np.bincount(np.clip(np.asarray(lags), 0, 200), minlength=201).astype(float)
        lag_hist /= lag_hist.sum()
        issue = np.array([per_bday if (as_of + timedelta(days=d)).weekday() < 5 else 0.0 for d in range(horizon)])
        issue[0] = 0.0                                                         # today's invoices are already in the open items
        mean = np.convolve(issue, lag_hist)[:horizon]
        out.append(Pattern(cell=cell, category=cat, mean=mean * (1 if kind == "ar" else -1), blocks=np.zeros((0, 7)),
                           label="Receipts from invoices not yet issued (run rate)" if kind == "ar" else "Payments for bills not yet received (run rate)", source="runrate", cv=min(cv, 0.6)))
    return out
