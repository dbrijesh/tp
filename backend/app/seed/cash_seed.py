"""Seed for cash projection (SPEC_CASH_PROJECTION 13, "Seed data additions"), Northwind only.

Sized from Northwind's own cash so the story works at any seed scale:
- 24 months of cash history tagged by layer (cash_actual)
- ~600 open customer invoices across 80 customers, incl. Pacific Freight Pty (CP_014) paying about 31 days late, and three logistics customers who have
  recently paid about a week later than usual (the Forecast Coach finds this)
- ~300 open supplier bills, some deferrable, a few with early-pay discounts
- payroll, payroll taxes, contractors, rent and tax instalments as recurring series (L1); two term loans and a $75M undrawn revolver
- a capex plan with deferrable items, one of them added today, and a promised-date change on a Pacific Freight invoice made today, so
  "what changed since Friday" has real causes
- a monthly lessor payment that is in history but in no schedule (the Coach proposes adding it)
- buffers, a covenant floor and an investment ceiling; engine settings

Deterministic (own RNG) and idempotent (skips a company that already has open items)."""
from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, insert, select

from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.models.accounts import Account, AccountBalance
from app.models.cash import CashActual, CashBuffer, CashOpenItem, CashPlanItem, CashSettings, CashStressTemplate
from app.models.identity import Company, LegalEntity
from app.models.ops import Loan, LoanSchedule
from app.models.payments import Payee, RecurringSeries
from app.simulators.fx import SEED_MID

CASH_TYPES = ("demand_deposit", "structured", "foreign_currency", "savings_investment")
EXCLUDE_SUBTYPES = ("cda", "zba_sub", "payroll", "disbursement")
SEGMENTS = ["logistics", "retail", "manufacturing", "healthcare", "technology", "energy", "food", "construction"]
EXTRA = ["Northgate", "Silverline", "Redwood", "Summit", "Harborview", "Ironbridge", "Lakeshore", "Crestview", "Bluewater", "Stonefield", "Oakridge", "Brightpath",
         "Westfield", "Granite", "Pinecrest", "Riverside", "Highland", "Maplewood", "Clearwater", "Sunrise", "Kingsway", "Fairview", "Goldleaf", "Sterling"]
KINDS = ["Logistics", "Retail", "Foods", "Health", "Systems", "Energy", "Industries", "Group", "Partners", "Supply", "Holdings", "Trading"]
SUPPLIERS = ["Apex Industrial Supply", "BlueRiver Packaging", "Cobalt Office Solutions", "Delta Freight Services", "Evergreen Energy Co", "Falcon Steel Works", "Granite Logistics",
             "Horizon IT Services", "Ironwood Components", "Juniper Chemicals", "Keystone Plastics", "Lumen Electrical", "Meridian Freight", "Nova Precision Tools", "Orchid Textiles"]
DRIFT = ("CP_021", "CP_022", "CP_023")   # logistics customers who have slipped lately


def _d(x: float) -> Decimal:
    return Decimal(str(round(x, 2)))


def _bd(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def seed_cash(s, rng, ctx) -> None:  # noqa: ANN001, ARG001  (own RNG so the data does not depend on earlier seed steps)
    r = random.Random(2026)
    co = s.scalar(select(Company).where(Company.short_code == "northwind"))
    if co is None or s.scalar(select(func.count()).select_from(CashOpenItem).where(CashOpenItem.company_id == co.id)):
        return
    today = clock.today()
    now = utcnow()
    ents = {e.name: e.id for e in s.scalars(select(LegalEntity).where(LegalEntity.company_id == co.id)).all()}
    accts = s.execute(select(Account, AccountBalance.current_available).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id == co.id, Account.is_external.is_(False), Account.status == "open", Account.account_type.in_(CASH_TYPES), Account.account_subtype.notin_(EXCLUDE_SUBTYPES))).all()
    if not accts:
        return
    cash = sum(float(b or 0) * SEED_MID.get(a.currency, 1.0) for a, b in accts)
    usd = [(a, float(b or 0)) for a, b in accts if a.currency == "USD"]
    master = max(usd, key=lambda x: x[1])[0]
    hold_ent = next((v for k, v in ents.items() if "Holdings" in k), master.legal_entity_id)
    ops = [a for a, b in usd if a.legal_entity_id == hold_ent and a.account_subtype == "operating"]
    hold = max(ops, key=lambda a: next(b for x, b in usd if x.id == a.id)) if ops else master
    R = 0.13 * cash                                     # gross customer receipts per week, sized to the cash balance
    start = today - timedelta(days=730)

    actual_rows: list[dict] = []

    def act(d: date, amount: float, category: str, layer: str, src: str, ref: str | None = None, cp: str | None = None, account: Account | None = None, ccy_amount: float | None = None) -> None:
        a = account or master
        actual_rows.append({"id": uuid7(), "company_id": co.id, "entity_id": a.legal_entity_id, "account_id": a.id, "currency": a.currency, "date": d.isoformat(),
                            "amount": _d(amount), "category": category, "layer": layer, "counterparty_ref": cp, "source_type": src, "source_ref": ref})

    # ---- customers and invoices (L2) ---------------------------------------------------------------------------------------------------------------
    names = ["Pacific Freight Pty", "Pacific Freight Logistics Inc"]
    pool = [f"{a} {b}" for a in EXTRA for b in KINDS]
    r.shuffle(pool)
    for n in pool:
        if len(names) >= 80:
            break
        if n not in names:
            names.append(n)
    customers = []
    weights = [r.paretovariate(1.6) for _ in names]
    tw = sum(weights[2:])
    for i, n in enumerate(names):
        ref = f"CP_{i + 14:03d}"
        seg = "logistics" if (i < 2 or ref in DRIFT) else SEGMENTS[i % len(SEGMENTS)]
        share = 0.075 if i == 0 else 0.007 if i == 1 else weights[i] / tw * 0.918
        freq = 4 if i == 0 else (2 if share < 0.003 else 1)
        mu = 31.0 if i == 0 else max(-4.0, r.gauss(5, 6))
        sd = 5.0 if i == 0 else max(1.5, r.uniform(2, 7))
        terms = 30 if i == 0 else r.choice([30, 30, 30, 45, 60])
        ccy = "EUR" if (i % 5 == 3) else "USD"
        customers.append({"ref": ref, "name": n, "segment": seg, "share": share, "freq": freq, "mu": mu, "sd": sd, "terms": terms, "ccy": ccy})
    open_rows, paid_rows = [], []
    for c in customers:
        k = 0
        d = start - timedelta(days=c["terms"] + 70) + timedelta(days=r.randint(0, 6))
        while d < today:
            season = 1 + 0.08 * (1 if d.month in (3, 6, 9, 11) else 0) - 0.1 * (1 if d.month == 12 and d.day > 20 else 0)
            growth = 1 + 0.06 * ((d - start).days / 730)
            usd_amt = c["share"] * R * c["freq"] * season * growth * r.lognormvariate(0, 0.22) / 1.03
            amt = usd_amt / SEED_MID["EUR"] if c["ccy"] == "EUR" else usd_amt
            issue = _bd(d)
            due = issue + timedelta(days=c["terms"])
            late = r.gauss(c["mu"], c["sd"]) + (r.uniform(15, 40) if r.random() < 0.04 else 0)
            if c["ref"] in DRIFT and due >= today - timedelta(days=40):
                late += 7.5
            paid = _bd(due + timedelta(days=int(round(late))))
            k += 1
            row = {"id": uuid7(), "company_id": co.id, "kind": "ar", "entity_id": master.legal_entity_id, "account_id": master.id, "ref": f"INV-{c['ref'][3:]}-{k:04d}",
                   "counterparty_ref": c["ref"], "counterparty_name": c["name"], "segment": c["segment"], "category": "customer_receipts", "currency": c["ccy"], "amount": _d(amt),
                   "issue_date": issue.isoformat(), "due_date": due.isoformat(), "source": "seed", "deferrable": False, "discount_bps": 0, "created_at": now, "updated_at": now, "version": 1}
            if r.random() < 0.008 and due < today - timedelta(days=120):
                open_rows.append({**row, "status": "written_off", "paid_date": None})
            elif paid < today and issue < today:
                paid_rows.append({**row, "status": "paid", "paid_date": paid.isoformat()})
                if paid >= start:
                    act(paid, usd_amt, "customer_receipts", "L2", "ar", row["ref"], c["ref"])
            else:
                open_rows.append({**row, "status": "open", "paid_date": None})
            d += timedelta(days=7 * c["freq"])
    # ---- suppliers and bills (L2) -------------------------------------------------------------------------------------------------------------------
    sup_names = SUPPLIERS + [f"{a} {b}" for a in EXTRA[::-1] for b in ("Services", "Materials", "Components", "Transport")]
    sw = [r.paretovariate(1.8) for _ in range(70)]
    tsw = sum(sw)
    S = 0.75 * R
    for i in range(70):
        ref = f"SP_{i + 1:03d}"
        share = sw[i] / tsw
        freq = 2 if share < 0.004 else 1
        thursday = i % 10 < 3
        discount = 200 if i % 15 == 7 else 0
        deferrable = i % 10 < 7
        ccy = "EUR" if i % 4 == 1 else "USD"
        d = start - timedelta(days=60) + timedelta(days=r.randint(0, 6))
        k = 0
        while d < today:
            usd_amt = share * S * freq * r.lognormvariate(0, 0.18) * (1 + 0.05 * ((d - start).days / 730))
            amt = usd_amt / SEED_MID["EUR"] if ccy == "EUR" else usd_amt
            issue = _bd(d)
            due = issue + timedelta(days=30)
            pay = issue + timedelta(days=10) if discount else due
            if thursday:
                pay = pay + timedelta(days=(3 - pay.weekday()) % 7)
            pay = _bd(pay)
            k += 1
            row = {"id": uuid7(), "company_id": co.id, "kind": "ap", "entity_id": master.legal_entity_id, "account_id": master.id, "ref": f"BILL-{ref[3:]}-{k:04d}",
                   "counterparty_ref": ref, "counterparty_name": sup_names[i % len(sup_names)], "segment": None, "category": "supplier_payments", "currency": ccy, "amount": _d(amt),
                   "issue_date": issue.isoformat(), "due_date": due.isoformat(), "source": "seed", "deferrable": deferrable, "latest_date": (due + timedelta(days=21)).isoformat() if deferrable else None,
                   "discount_bps": discount, "created_at": now, "updated_at": now, "version": 1}
            if pay < today:
                paid_rows.append({**row, "status": "paid", "paid_date": pay.isoformat()})
                if pay >= start:
                    act(pay, -usd_amt, "supplier_payments", "L2", "ap", row["ref"], ref)
            else:
                open_rows.append({**row, "status": "open", "paid_date": None})
            d += timedelta(days=7 * freq)
    for rows in (paid_rows, open_rows):
        for i in range(0, len(rows), 2000):
            s.execute(insert(CashOpenItem), [{"latest_date": None, **x} for x in rows[i:i + 2000]])
    # a promised-date change on Pacific Freight's next invoice, made today (shows as a timing change since Friday)
    pf = sorted([x for x in open_rows if x["counterparty_ref"] == "CP_014" and x["status"] == "open"], key=lambda x: x["due_date"])
    if pf:
        it = s.get(CashOpenItem, pf[0]["id"])
        base = date.fromisoformat(it.due_date) + timedelta(days=31)
        it.expected_date = _bd(max(base, today + timedelta(days=7)) + timedelta(days=14)).isoformat()
        it.expected_note = "Customer moved its payment run by two weeks"
        it.expected_set_at = now

    # ---- committed items: recurring series (L1) -----------------------------------------------------------------------------------------------------
    payee = s.scalar(select(Payee.id).where(Payee.company_id == co.id).limit(1))
    series = [
        ("Payroll (bi-weekly)", "biweekly", 4, 0.355 * R, "payroll"),
        ("Payroll taxes", "biweekly", 4, 0.095 * R, "payroll_taxes"),
        ("Contractors (weekly)", "weekly", 2, 0.07 * R, "payroll"),
        ("Rent, head office", "monthly_day", 1, 0.04 * R, "rent_leases"),
        ("Sales and use tax", "monthly_day", 20, 0.04 * R, "indirect_tax"),
        ("Corporate tax instalment", "quarterly", 15, 0.5 * R, "corporate_tax"),
    ]
    first_fri = today + timedelta(days=(4 - today.weekday()) % 7)
    for name, freq, day, amt, cat in series:
        if freq == "biweekly":
            st = first_fri - timedelta(days=7 * 104)
        elif freq == "weekly":
            st = today - timedelta(days=730) + timedelta(days=(2 - (today - timedelta(days=730)).weekday()) % 7)
        elif freq == "quarterly":
            st = date(today.year - 2, 1, day)
        else:
            st = date(today.year - 2, today.month, day)
        sid = uuid7()
        s.add(RecurringSeries(id=sid, company_id=co.id, kind="payment", name=name, schedule_json={"frequency": freq, "start": st.isoformat(), "day": day, "holiday_rule": "after"},
                              end_rule_json={"type": "never"}, next_run_date=today.isoformat(), status="active", auto_approve=False, lead_days=3,
                              template_payload_json={"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": master.id, "payee_id": payee,
                                                     "amount": str(_d(amt)), "remittance_text": name, "entry_mode": "recurring", "_cash_category": cat, "_auto_approve": False}))
        step = {"weekly": 7, "biweekly": 14}.get(freq)
        d = st
        while d < today:
            if d >= start:
                act(_bd(d), -amt * r.uniform(0.98, 1.02), cat, "L1", "series", sid)
            if step:
                d += timedelta(days=step)
            else:
                m = d.month + (3 if freq == "quarterly" else 1)
                d = date(d.year + (m - 1) // 12, (m - 1) % 12 + 1, min(day, 28))

    # ---- debt: two term loans and an undrawn revolver ------------------------------------------------------------------------------------------------
    for name, principal, rate_, every, pay_ in (("Term loan A", 4.0 * R, Decimal("0.068"), 3, 0.28 * R), ("Term loan B", 2.0 * R, Decimal("0.072"), 6, 0.16 * R)):
        acct = Account(id=uuid7(), company_id=co.id, legal_entity_id=master.legal_entity_id, account_number_last4=f"{r.randint(1000, 9999)}", account_type="credit", account_subtype="term_loan",
                       currency="USD", nickname=name, status="open", opened_at=(today - timedelta(days=900)).isoformat())
        s.add(acct)
        s.flush()
        s.add(AccountBalance(account_id=acct.id, company_id=co.id, opening_ledger=-_d(principal), closing_ledger=-_d(principal), current_ledger=-_d(principal), current_available=Decimal(0)))
        loan = Loan(id=uuid7(), company_id=co.id, account_id=acct.id, loan_type="term", principal=_d(principal), original_principal=_d(principal * 1.5), rate=rate_, rate_index="SOFR + 2.10%",
                    maturity_date=(today + timedelta(days=1460)).isoformat(), status="active", name=name)
        s.add(loan)
        s.flush()
        bal = principal
        k = 0
        for mth in range(-24, 25):
            yy, mm = today.year + (today.month - 1 + mth) // 12, (today.month - 1 + mth) % 12 + 1
            due = _bd(date(yy, mm, 25))
            interest = bal * float(rate_) / 12
            prin = pay_ if (mth % every == 0) else 0.0
            bal = max(bal - prin, 0.0)
            k += 1
            s.add(LoanSchedule(loan_id=loan.id, seq=k, due_date=due.isoformat(), principal=_d(prin), interest=_d(interest), balance=_d(bal), paid=due < today))
            if start <= due < today:
                act(due, -interest, "debt_interest", "L1", "loan", loan.id)
                if prin:
                    act(due, -prin, "debt_principal", "L1", "loan", loan.id)
    racct = Account(id=uuid7(), company_id=co.id, legal_entity_id=master.legal_entity_id, account_number_last4=f"{r.randint(1000, 9999)}", account_type="credit", account_subtype="revolver",
                    currency="USD", nickname="Revolving credit facility", status="open", opened_at=(today - timedelta(days=500)).isoformat())
    s.add(racct)
    s.flush()
    s.add(AccountBalance(account_id=racct.id, company_id=co.id, current_available=Decimal(0)))
    s.add(Loan(id=uuid7(), company_id=co.id, account_id=racct.id, loan_type="revolver", principal=Decimal(0), credit_limit=Decimal(75_000_000), available_credit=Decimal(75_000_000),
               rate=Decimal("0.061"), rate_index="SOFR + 2.25%", maturity_date=(today + timedelta(days=1100)).isoformat(), status="active", name="Revolving credit facility"))

    # ---- pattern history (L3): card receipts, fees, interest, and a lessor that is in no schedule ----------------------------------------------------
    for i in range((today - start).days):
        d = start + timedelta(days=i)
        wk = d.weekday()
        card = 0.022 * R * (1.0 if wk < 5 else 0.45) * (1.25 if d.month == 12 else 1.0) * r.lognormvariate(0, 0.18)
        act(d, card, "card_receipts", "L3", "pattern")
        if wk < 5:
            act(d, -0.0015 * R * r.lognormvariate(0, 0.3), "fees", "L3", "pattern")
            act(d, (0.006 * R if r.random() < 0.3 else 0.0012 * R) * r.lognormvariate(0, 0.4), "other_in", "L3", "pattern")
            act(d, -0.004 * R * r.lognormvariate(0, 0.5), "other_out", "L3", "pattern")
        if d.day == 1 or (d.day <= 3 and wk == 0):
            pass
        if d.day == 3:
            act(_bd(d), -0.024 * R, "rent_leases", "L3", "pattern", None, "LS_001")
        if (d + timedelta(days=1)).month != d.month:
            act(d, 0.0035 * R, "interest_received", "L3", "pattern")
    # Existing bank transactions are not copied into the cash ledger: their sizes do not reconcile with the seeded receivables and payables.
    # In production the prior-day load (BJ-28) tags each posted transaction by layer (CP-17) and appends it here.
    for i in range(0, len(actual_rows), 5000):
        s.execute(insert(CashActual), actual_rows[i:i + 5000])

    # ---- plan items (L4): capex, one of them added today -------------------------------------------------------------------------------------------
    first_mon = today - timedelta(days=today.weekday())
    for wk, frac, desc, new in ((7, 0.17, "Equipment capex: packaging line", False), (9, 0.08, "IT capex: data centre refresh", True), (11, 0.095, "Plant capex: warehouse racking", False)):
        s.add(CashPlanItem(id=uuid7(), company_id=co.id, entity_id=hold.legal_entity_id, account_id=hold.id, currency="USD", date=(first_mon + timedelta(days=7 * wk + 2)).isoformat(),
                           amount=_d(frac * R), direction="out", category="capex", description=desc, deferrable=True, latest_date=(first_mon + timedelta(days=7 * 12 + 4)).isoformat(),
                           defer_penalty_bps=50, created_at=now if new else now - timedelta(days=30), updated_at=now))
    s.add(CashPlanItem(id=uuid7(), company_id=co.id, entity_id=hold.legal_entity_id, account_id=hold.id, currency="USD", date=(first_mon + timedelta(days=7 * 5 + 1)).isoformat(),
                       amount=_d(0.05 * R), direction="in", category="other_in", description="Insurance claim settlement", probability_bps=7000, created_at=now - timedelta(days=20), updated_at=now))

    # ---- buffers and settings ------------------------------------------------------------------------------------------------------------------------------
    buf = round(cash * 0.81 / 1_000_000) * 1_000_000           # a placeholder: the first refresh calibrates it (calibrate_buffer below)
    s.add(CashBuffer(id=uuid7(), company_id=co.id, scope_type="company", scope_id=co.id, kind="buffer", amount=Decimal(buf), currency="USD", label="Minimum operating cash"))
    s.add(CashBuffer(id=uuid7(), company_id=co.id, scope_type="entity", scope_id=hold.legal_entity_id, kind="buffer", amount=Decimal(2_000_000), currency="USD", label="Holdings minimum cash"))
    s.add(CashBuffer(id=uuid7(), company_id=co.id, scope_type="company", scope_id=co.id, kind="covenant", amount=Decimal(round(cash * 0.55 / 5_000_000) * 5_000_000), currency="USD",
                     label="Minimum liquidity covenant (term loans)"))
    s.add(CashBuffer(id=uuid7(), company_id=co.id, scope_type="company", scope_id=co.id, kind="ceiling", amount=Decimal(round(cash * 1.2 / 5_000_000) * 5_000_000), currency="USD",
                     label="Idle cash ceiling"))
    s.add(CashSettings(id=uuid7(), company_id=co.id, settings_json={"comfort_bps": 1500, "paths": 2000, "interactive_paths": 500, "range_pct": 80, "reporting_currency": "USD",
                                                                    "balance_basis": "available", "fx_vol": {"EUR": 0.08, "GBP": 0.09, "JPY": 0.10}, "pending_slip_bps": 1000,
                                                                    "master_account_id": master.id, "counterparty_names": {"LS_001": "Harbourview Properties"}, "bank_view_opt_in": True, "calibrate_buffer": True, "cash_types": list(CASH_TYPES), "exclude_subtypes": list(EXCLUDE_SUBTYPES)}))
    if not s.scalar(select(func.count()).select_from(CashStressTemplate).where(CashStressTemplate.published_by == "bank")):
        s.add(CashStressTemplate(id=uuid7(), company_id=None, code="bank_card_down25", name="Card and retail receipts down 25% (bank scenario)",
                                 description="Published by Demo Bank for all clients: a sharp fall in card spending for 6 weeks.",
                                 levers_json=[{"type": "volume_shock", "category": "card_receipts", "pct": -25, "weeks": 6}], published_by="bank"))
    print(f"  cash: {len(open_rows)} open items, {len(paid_rows)} paid, {len(actual_rows)} history rows, buffer {buf:,.0f}")
