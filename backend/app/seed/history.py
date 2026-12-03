"""Seed transactions, balances, balance snapshots and statements (SPEC 8.2, 11).
13 months of dense daily history + sparse 7-year history (month-end balances, statements, sampled transactions).
Rows are written with raw sqlite3 executemany for speed; amounts are integer minor units (x10^4)."""
from __future__ import annotations

import random
import uuid
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import registries as R
from app.core.clock import clock
from app.core.holidays_gen import holidays_for
from app.core.types import uuid7
from app.models.accounts import Transaction
from app.simulators import names
from app.simulators.fx import rates

COLS = [c.name for c in Transaction.__table__.columns]
BIG = 10_000  # minor unit factor (4 decimals)
LEDGER_STATUSES = {"posted", "float", "returned"}
TAGS = ["q3-close", "capex", "intercompany", "reviewed", "audit-sample", "disputed", "one-off", "recurring"]

# bai code -> (rail, extra fields) used by the coverage pass
BAI_RAIL = {
    "108": ("adjustment", {}), "115": ("lockbox", {}), "116": ("lockbox", {}), "118": ("lockbox", {}), "120": ("ach", {"sec_code": "CTX", "addenda_type": "EDI820"}),
    "142": ("ach", {"sec_code": "CCD"}), "143": ("ach", {"sec_code": "CCD"}), "146": ("return", {"sec_code": "CCD"}), "154": ("ach", {"sec_code": "CCD"}),
    "165": ("ach", {"sec_code": "PPD"}), "166": ("ach", {"sec_code": "CCD"}), "169": ("ach", {"sec_code": "CCD"}), "171": ("loan", {}), "174": ("check_deposit", {}),
    "175": ("check_deposit", {}), "180": ("branch_deposit", {}), "186": ("fee", {}), "191": ("intl_wire", {}), "195": ("wire", {}), "196": ("wire", {}),
    "201": ("internal", {}), "206": ("rdc", {}), "208": ("cash", {}), "210": ("adjustment", {}), "232": ("zba", {}), "233": ("sweep", {}), "250": ("interest", {}),
    "251": ("sweep", {}), "252": ("adjustment", {}), "255": ("interest", {}), "260": ("card", {}), "266": ("card", {}), "301": ("loan", {}), "320": ("fx", {}),
    "399": ("adjustment", {}), "408": ("adjustment", {}), "451": ("ach", {"sec_code": "CCD"}), "452": ("ach", {"sec_code": "PPD"}), "455": ("ach", {"sec_code": "CCD"}),
    "456": ("return", {"sec_code": "CCD"}), "462": ("ach", {"sec_code": "CCD"}), "468": ("ach", {"sec_code": "CCD"}), "469": ("ach", {"sec_code": "CCD"}),
    "475": ("check_paid", {}), "476": ("check_paid", {}), "477": ("check_paid", {}), "481": ("fee", {}), "491": ("intl_wire", {}), "495": ("wire", {}), "496": ("wire", {}),
    "501": ("internal", {}), "502": ("return", {}), "506": ("adjustment", {}), "508": ("cash", {}), "513": ("atm", {}), "532": ("zba", {}), "533": ("sweep", {}),
    "551": ("sweep", {}), "555": ("loan", {}), "557": ("loan", {}), "561": ("loan", {}), "575": ("card", {}), "581": ("fx", {}), "661": ("fee", {}), "666": ("fee", {}),
    "672": ("fee", {}), "673": ("fee", {}), "674": ("fee", {}), "699": ("adjustment", {}),
}
RAIL_SEC_CYCLE = ["CCD", "CCD+", "CTX", "PPD", "PPD+", "IAT", "WEB", "TEL", "ARC", "BOC", "POP", "RCK", "CIE", "ENR", "ACK", "ATX", "COR", "DNE"]


class Gen:
    def __init__(self, rng: random.Random, today: date, bdays: list[date]):
        self.rng = rng
        self.today = today
        self.bdays = bdays
        self.chk: dict[str, int] = {}
        self.mid = dict(rates.mid)
        self.tags: list[tuple] = []
        self.notes: list[tuple] = []
        self.tpl = {c: None for c in COLS}

    def base_minor(self, amt_minor: int, ccy: str) -> int:
        return int(amt_minor * self.mid.get(ccy, 1.0))

    def row(self, acct: dict, d: date, dc: str, cents: int, bai: str, rail: str, desc: str, status: str = "posted", **kw) -> tuple[dict, int]:
        rng = self.rng
        r = dict(self.tpl)
        group, _d, _dc = R.BAI2_CODES.get(bai, ("miscellaneous", "", dc))
        ccy = acct["currency"]
        minor = cents * 100
        iso = d.isoformat()
        hour = rng.randint(8, 18)
        r.update(id=uuid7(), company_id=acct["company_id"], account_id=acct["id"], posted_date=iso, value_date=iso, report_date=iso,
                 posted_at=f"{iso}T{hour + 4:02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}.000Z", status=status, dc=dc, amount=minor, currency=ccy,
                 base_amount=self.base_minor(minor, ccy), bai_type_code=bai, bai_group=group, rail=rail, description=desc[:240],
                 bank_ref=f"B{rng.randint(10**9, 10**10 - 1)}", source_format="core", float_days=0, same_day=0, reconciled=0, dispute_open=0, has_note=0, flagged=0,
                 stop_hit=0, originated_in_portal=0, created_at=f"{iso}T00:00:00.000Z")
        if acct.get("external"):
            r["source_format"] = acct["source"] if rng.random() < 0.88 else "camt054"
            r["file_received_date"] = (d + timedelta(days=1)).isoformat()
        for k, v in kw.items():
            r[k] = v
        if status == "pending":
            r["expected_post_date"] = self.next_bday(d).isoformat()
        r["category"] = r["category"] or rng.choice(R.TXN_CATEGORIES)
        eff = minor if (dc == "C") else -minor
        return r, (eff if status in LEDGER_STATUSES else 0)

    def next_bday(self, d: date) -> date:
        i = bisect_left(self.bdays, d)
        while i < len(self.bdays) and self.bdays[i] <= d:
            i += 1
        return self.bdays[i] if i < len(self.bdays) else d + timedelta(days=1)

    def trace(self) -> str:
        return f"02100002{self.rng.randint(0, 9999999):07d}"

    def check_no(self, acct_id: str) -> str:
        n = self.chk.get(acct_id) or self.rng.randint(10000, 60000)
        self.chk[acct_id] = n + 1
        return str(n)


def kinds_for(acct: dict) -> list[tuple[str, float]]:
    st = acct["subtype"]
    cat = acct["category"]
    if acct["external"]:
        return [("ach_in", 3), ("ach_debit", 2), ("wire_in", 1), ("wire_out", 1), ("check_paid", 2), ("fee", 0.3)]
    if st == "payroll":
        return [("payroll", 4), ("ach_debit", 1), ("book_in", 2), ("fee", 0.4), ("tax", 1)]
    if st in ("disbursement",):
        return [("check_paid", 6), ("ach_out", 3), ("wire_out", 1), ("book_in", 1.5), ("fee", 0.3)]
    if st in ("cda",):
        return [("check_paid", 9), ("book_in", 1.5), ("fee", 0.2)]
    if st in ("lockbox_wholesale", "lockbox_retail"):
        return [("lockbox", 9), ("ach_in", 1.5), ("book_out", 1)]
    if st in ("deposit_only", "small_business_checking"):
        return [("deposit", 4), ("rdc", 3), ("cash_dep", 1), ("branch_dep", 1), ("book_out", 1), ("card", 1.2)]
    if st == "zba_sub":
        return [("check_paid", 3), ("ach_debit", 2), ("deposit", 2), ("card", 2), ("ach_in", 1)]
    if st in ("zba_master", "concentration_master"):
        return [("ach_in", 3), ("wire_in", 2), ("wire_out", 2), ("ach_out", 2), ("rtp_in", 1), ("book_out", 1.5), ("book_in", 1.5), ("fx", 0.3)]
    if cat == "foreign_currency":
        return [("wire_in", 3), ("wire_out", 3), ("ach_in", 1), ("fx", 1), ("fee", 0.5)]
    if cat == "virtual":
        return [("ach_in", 4), ("wire_in", 2), ("rtp_in", 2), ("lockbox", 1)]
    if cat in ("savings_investment", "fiduciary"):
        return [("deposit", 2), ("book_out", 1.5), ("book_in", 1.5), ("wire_in", 0.5), ("interest", 1)]
    if cat == "credit":
        return []
    if cat == "consumer":
        return [("card", 3), ("ach_debit", 2), ("deposit", 1), ("atm", 1), ("cash_dep", 0.5)]
    return [("ach_in", 4), ("ach_debit", 3), ("check_paid", 3), ("wire_in", 1), ("wire_out", 1), ("card", 1.5), ("deposit", 2), ("fee", 0.5), ("rtp_in", 0.5), ("ach_out", 2),
            ("book_in", 1), ("book_out", 1)]


def target_count(acct: dict, scale: float, rng: random.Random) -> int:
    st = acct["subtype"]
    base = {"operating": 900, "concentration_master": 700, "payroll": 260, "disbursement": 700, "cda": 450, "lockbox_wholesale": 500, "lockbox_retail": 420,
            "deposit_only": 300, "zba_master": 450, "zba_sub": 120, "analysed_checking": 200, "interest_checking": 150, "small_business_checking": 120}.get(st)
    if base is None:
        base = 40 if acct["category"] in ("fiduciary", "savings_investment", "virtual") else 85
    if acct["category"] == "credit":
        return 0
    if acct["status"] in ("closed",):
        base = 8
    elif acct["status"] in ("dormant",):
        base = 5
    if acct["ckey"] in ("greenfield", "harbor", "riverton"):
        base = int(base * 1.15)
    if acct["ckey"] == "maple":
        base = 520
    return max(3, int(base * (scale if scale < 1 else 1) * (0.8 + 0.4 * rng.random())))


def make_kind(g: Gen, acct: dict, d: date, kind: str, size: float, status: str = "posted") -> tuple[dict, int] | None:  # noqa: C901
    rng = g.rng
    cust, vend = rng.choice(names.CUSTOMERS), rng.choice(names.VENDORS)
    cents = int(rng.choice([rng.uniform(150, 4500), rng.uniform(4500, 40000), rng.uniform(40000, 250000)]) * 100 * size / 10)
    cents = max(cents, 500)
    ccy = acct["currency"]
    if ccy == "JPY":
        cents *= 150
    if ccy == "INR":
        cents *= 80
    e2e = f"E2E{rng.randint(10**9, 10**10 - 1)}"
    if kind == "ach_in":
        sec = rng.choice(["CCD", "CCD", "CCD+", "CTX", "PPD", "WEB"])
        return g.row(acct, d, "C", cents, rng.choice(["142", "165", "142"]), "ach", f"ACH CREDIT {cust} {rng.choice(names.MEMOS)}", status, counterparty_name=cust,
                     counterparty_bank=rng.choice(names.BANK_NAMES), counterparty_account_last4=f"{rng.randint(0, 9999):04d}", counterparty_country="US", sec_code=sec, rail_subtype=sec,
                     addenda_type="remittance" if sec in ("CCD+", "CTX") else "none", ach_company_name=cust[:16].upper(), ach_company_id=f"1{rng.randint(10**8, 10**9 - 1)}",
                     ach_entry_desc="INV PYMT", trace_number=g.trace(), batch_number=f"{rng.randint(1, 999):03d}", same_day=int(rng.random() < 0.15),
                     remittance_text=f"INV {rng.randint(10000, 99999)}" if rng.random() < 0.5 else None, category="Customer receipt", customer_ref=f"CR{rng.randint(10**5, 10**6)}")
    if kind == "ach_debit":
        o = rng.choice(names.ORIGINATORS)
        return g.row(acct, d, "D", min(cents, 2_500_000), rng.choice(["451", "455", "452"]), "ach", f"ACH DEBIT {o[0]} {o[2]}", status, counterparty_name=o[0].title(),
                     sec_code="CCD", rail_subtype="CCD", ach_company_name=o[0], ach_company_id=o[1], ach_entry_desc=o[2], trace_number=g.trace(), addenda_type="none",
                     category="Tax" if "TAX" in o[0] else "Utilities" if "UTILITY" in o[0] else "Insurance" if "INSUR" in o[0] else "Vendor payment")
    if kind == "ach_out":
        return g.row(acct, d, "D", cents, "469", "ach", f"ACH CREDIT ORIGINATED {vend}", status, counterparty_name=vend, sec_code=rng.choice(["CCD", "CCD+", "CTX"]),
                     rail_subtype="CCD", ach_entry_desc="VENDOR", trace_number=g.trace(), counterparty_account_last4=f"{rng.randint(0, 9999):04d}", batch_number=f"{rng.randint(1, 999):03d}",
                     originated_in_portal=int(rng.random() < 0.5), origination_channel=rng.choice(["portal", "import", "template", "recurring", "api"]), category="Vendor payment",
                     customer_ref=f"PO{rng.randint(10**4, 10**5)}")
    if kind == "payroll":
        return g.row(acct, d, "D", cents * 3, "469", "ach", "ACH PAYROLL BATCH PPD", status, counterparty_name="Payroll batch", sec_code="PPD", rail_subtype="PPD",
                     ach_company_name="PAYROLL", ach_company_id="1550000001", ach_entry_desc="PAYROLL", batch_number=f"{rng.randint(1, 999):03d}", trace_number=g.trace(),
                     originated_in_portal=1, origination_channel="template", category="Payroll", addenda_type="none")
    if kind == "tax":
        return g.row(acct, d, "D", cents, "469", "ach", "ACH TAX PAYMENT USATAXPYMT", status, counterparty_name="IRS", sec_code="CCD+", rail_subtype="CCD+", addenda_type="TXP",
                     ach_entry_desc="USATAXPYMT", ach_company_name="IRS", ach_company_id="2220000001", trace_number=g.trace(), addenda_text="TXP*941*94105*240930*T*1250000\\",
                     category="Tax", originated_in_portal=1, origination_channel="template")
    if kind == "wire_in":
        return g.row(acct, d, "C", cents * 4, "195" if ccy == "USD" else "191", "wire" if ccy == "USD" else "intl_wire", f"INCOMING WIRE {cust}", status, counterparty_name=cust,
                     rail_subtype=rng.choice(["customer", "customer", "bank_to_bank", "return"]), counterparty_bank=rng.choice(names.BANK_NAMES), counterparty_country="US" if ccy == "USD" else "DE",
                     imad=f"{d:%Y%m%d}MMQFMP{rng.randint(10**5, 10**6 - 1)}", omad=f"{d:%Y%m%d}B1QDRC{rng.randint(10**5, 10**6 - 1)}", uetr=str(uuid.uuid4()) if ccy != "USD" else None,
                     remittance_text=f"INV {rng.randint(10000, 99999)} {rng.choice(names.MEMOS)}", category="Customer receipt", end_to_end_id=e2e, ultimate_party=cust)
    if kind == "wire_out":
        intl = ccy != "USD" or rng.random() < 0.1
        return g.row(acct, d, "D", cents * 2, "491" if intl else "495", "intl_wire" if intl else "wire", f"OUTGOING WIRE {vend}", status, counterparty_name=vend,
                     rail_subtype=rng.choice(["customer", "customer", "bank_to_bank", "drawdown"]), counterparty_bank=rng.choice(names.BANK_NAMES), counterparty_country="DE" if intl else "US",
                     imad=f"{d:%Y%m%d}MMQFMP{rng.randint(10**5, 10**6 - 1)}", uetr=str(uuid.uuid4()) if intl else None, end_to_end_id=e2e, category="Vendor payment",
                     originated_in_portal=int(rng.random() < 0.6), origination_channel="portal", customer_ref=f"PO{rng.randint(10**4, 10**5)}")
    if kind == "rtp_in":
        net = rng.choice(["rtp", "fednow"])
        return g.row(acct, d, "C", min(cents, 9_000_000), "195", net, f"{net.upper()} CREDIT {cust}", status, counterparty_name=cust, rail_subtype=rng.choice(["credit_transfer", "rfp_payment", "credit_transfer"]),
                     end_to_end_id=e2e, category="Customer receipt", remittance_text=f"RFP {rng.randint(1000, 9999)}")
    if kind == "check_paid":
        num = g.check_no(acct["id"])
        pp = rng.choices(["matched", "exception_paid", "exception_returned"], [92, 5, 3])[0]
        return g.row(acct, d, "D", cents, "475" if acct["subtype"] != "cda" else rng.choice(["475", "477"]), "check_paid", f"CHECK PAID #{num}", status, counterparty_name=vend,
                     check_number=num, check_issue_date=(d - timedelta(days=rng.randint(3, 20))).isoformat(), check_paid_date=d.isoformat(), image_front_key=f"chk-{num}",
                     image_back_key=f"chkb-{num}", pp_status=pp, stop_hit=int(rng.random() < 0.004), category="Vendor payment")
    if kind == "lockbox":
        return g.row(acct, d, "C", cents, rng.choice(["115", "116", "115"]), "lockbox", f"LOCKBOX DEPOSIT {cust}", status, counterparty_name=cust, lockbox_number=f"LB{rng.randint(1000, 9999)}",
                     deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}", check_number=str(rng.randint(1000, 9999)), remittance_text=f"INV {rng.randint(10000, 99999)}, INV {rng.randint(10000, 99999)}",
                     image_front_key=f"lbx-{rng.randint(10**6, 10**7)}", category="Customer receipt", batch_number=f"{rng.randint(1, 999):03d}")
    if kind == "deposit":
        return g.row(acct, d, "C", cents, rng.choice(["174", "175"]), "check_deposit", "CHECK DEPOSIT", status if status != "posted" else rng.choices(["posted", "float"], [85, 15])[0],
                     deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}", float_days=rng.choice([1, 2]), check_number=str(rng.randint(1000, 9999)), counterparty_name=cust,
                     image_front_key=f"dep-{rng.randint(10**6, 10**7)}", category="Customer receipt")
    if kind == "rdc":
        return g.row(acct, d, "C", cents, "206", "rdc", "REMOTE DEPOSIT CAPTURE", status, deposit_ticket=f"RDC{rng.randint(10**5, 10**6 - 1)}", check_number=str(rng.randint(1000, 9999)),
                     counterparty_name=cust, image_front_key=f"rdc-{rng.randint(10**6, 10**7)}", category="Customer receipt")
    if kind == "cash_dep":
        return g.row(acct, d, "C", cents // 3, "208", "cash", "CASH DEPOSIT", status, category="Customer receipt", deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}")
    if kind == "branch_dep":
        return g.row(acct, d, "C", cents // 2, "180", "branch_deposit", "BRANCH DEPOSIT", status, deposit_ticket=f"DT{rng.randint(10**5, 10**6 - 1)}", category="Customer receipt")
    if kind == "atm":
        return g.row(acct, d, "D", min(cents, 60000), "513", "atm", "ATM WITHDRAWAL", status, category="Other")
    if kind == "card":
        if rng.random() < 0.5:
            return g.row(acct, d, "C", min(cents, 800_000), "266", "card", "CARD SETTLEMENT MERCHANT SERVICES", status, counterparty_name="Merchant services", category="Card settlement")
        return g.row(acct, d, "D", min(cents, 400_000), "575", "card", "CARD PURCHASE SETTLEMENT", status, counterparty_name=rng.choice(names.CARD_MERCHANTS)[0], category="Card settlement")
    if kind == "fee":
        return g.row(acct, d, "D", rng.randint(500, 25000), rng.choice(["661", "666", "672", "673", "674"]), "fee", "ANALYSIS / SERVICE FEE", status, category="Bank fee")
    if kind == "interest":
        return g.row(acct, d, "C", rng.randint(2000, 200000), "250", "interest", "INTEREST CREDIT", status, category="Interest")
    if kind == "fx":
        return g.row(acct, d, rng.choice(["C", "D"]), cents, "320" if rng.random() < 0.5 else "581", "fx", f"FX CONVERSION {rng.choice(['EUR/USD', 'GBP/USD', 'USD/INR'])}", status, category="Treasury")
    if kind in ("book_in", "book_out"):
        dc = "C" if kind == "book_in" else "D"
        return g.row(acct, d, dc, cents, "201" if dc == "C" else "501", rng.choice(["book", "internal"]), "INTERNAL TRANSFER " + ("FROM" if dc == "C" else "TO") + " " + rng.choice(["OPERATING", "PAYROLL", "RESERVE"]),
                     status, category="Transfer", originated_in_portal=int(rng.random() < 0.7), origination_channel="portal")
    return None


def seed_history(s: Session, rng: random.Random, ctx: dict) -> None:  # noqa: C901
    scale = ctx["scale"]
    full = scale >= 1
    today = clock.today()
    window = 395 if full else 75
    start = today - timedelta(days=window)
    hol = {d for d, _ in holidays_for("USD-FED", range(today.year - 8, today.year + 1))}
    all_days = [start + timedelta(days=i) for i in range((today - start).days + 1)]
    bdays = [d for d in all_days if d.weekday() < 5 and d.isoformat() not in hol]
    today_is_bday = today in set(bdays)
    last_bday = max(d for d in bdays if d < today) if bdays else today
    g = Gen(rng, today, bdays)
    accounts = ctx["accounts"]
    raw = s.connection().connection  # DBAPI connection shared with the session (same transaction)
    cur = raw.cursor()
    for trg in ("txn_ai", "txn_ad", "txn_au"):  # FTS triggers are recreated after the bulk load (much faster)
        cur.execute(f"DROP TRIGGER IF EXISTS {trg}")
    sql_txn = f'INSERT INTO "transaction" ({",".join(COLS)}) VALUES ({",".join("?" * len(COLS))})'
    ZERO_SWEEP = {"zba_sub"}
    batch: list[tuple] = []
    net_by_acct_day: dict[str, dict[date, int]] = {}
    series_len = len(bdays)
    total_rows = 0
    recent = set(bdays[-3:]) if len(bdays) >= 3 else set(bdays)
    kinds_cache: dict[str, tuple[list, list]] = {}

    def flush(force: bool = False) -> None:
        nonlocal batch, total_rows
        if batch and (force or len(batch) >= 8000):
            cur.executemany(sql_txn, batch)
            total_rows += len(batch)
            batch = []

    def add(acct: dict, rr: tuple[dict, int] | None, d: date) -> None:
        if rr is None:
            return
        r, eff = rr
        batch.append(tuple(r[c] for c in COLS))
        if eff:
            nets = net_by_acct_day.setdefault(acct["id"], {})
            nets[d] = nets.get(d, 0) + eff
        # tags / notes / flags
        x = rng.random()
        if x < 0.04:
            g.tags.append((r["id"], rng.choice(TAGS), acct["company_id"]))

    # ---------------- dense history ----------------
    for acct in accounts:
        ks = kinds_for(acct)
        if not ks:
            continue
        kinds_cache[acct["id"]] = ([k for k, _ in ks], [w for _, w in ks])
    size_map = {"operating": 8, "concentration_master": 30, "zba_master": 15, "disbursement": 5, "payroll": 6, "cda": 3, "lockbox_wholesale": 5, "lockbox_retail": 3,
                "deposit_only": 2, "commercial_checking": 1, "analysed_checking": 3, "interest_checking": 2}
    for acct in accounts:
        if acct["id"] not in kinds_cache:
            continue
        kinds, weights = kinds_cache[acct["id"]]
        n = target_count(acct, scale, rng)
        size = size_map.get(acct["subtype"], 1.2) * (0.5 + rng.random())
        if acct["ckey"] == "maple":
            size = 0.15
        elif acct["ckey"] == "riverton" and acct["subtype"] != "commercial_checking":
            size *= 2
        if acct["status"] == "closed":
            days = bdays[: max(5, len(bdays) // 3)]
        else:
            days = bdays
        # payroll: biweekly batches on Fridays
        if acct["subtype"] == "payroll":
            fridays = [d for d in days if d.weekday() == 4][::2]
            for d in fridays:
                add(acct, make_kind(g, acct, d, "payroll", size), d)
        for _ in range(n):
            d = days[min(len(days) - 1, int(len(days) * (1 - rng.random() ** 1.6)))]  # more weight on recent days
            kind = rng.choices(kinds, weights)[0]
            status = "posted"
            if d in recent and rng.random() < 0.07:
                status = rng.choices(["pending", "memo", "held"], [6, 2, 1])[0]
            add(acct, make_kind(g, acct, d, kind, size, status), d)
        flush()
    # ---------------- ledger entries for portal payments (registered by the payments seeder so balances tie out) ----------------
    for sp in ctx.get("payment_txns", []):
        d = sp["date"]
        if d > today or d < start:
            continue
        add(sp["acct"], g.row(sp["acct"], d, sp["dc"], sp["cents"], sp["bai"], sp["rail"], sp["desc"], "posted", **sp.get("kw", {})), d)
    flush()
    # ---------------- ZBA / target-balance daily sweeps ----------------
    by_id = {a["id"]: a for a in accounts}
    for acct in accounts:
        if acct["subtype"] in ZERO_SWEEP or acct["subtype"] == "target_balance_sub":
            if not acct["parent_id"] and acct["subtype"] == "zba_sub":
                continue
            master = by_id.get(acct["parent_id"]) if acct["parent_id"] else None
            if master is None:
                continue
            nets = net_by_acct_day.get(acct["id"], {})
            for d in sorted(nets):
                net = nets[d]
                if net == 0:
                    continue
                cents = abs(net) // 100
                if cents == 0:
                    continue
                if net > 0:  # surplus sweeps to master
                    add(acct, g.row(acct, d, "D", cents, "533", "zba", "ZBA SWEEP TO MASTER", category="Treasury", counterparty_name=master["nick"]), d)
                    add(master, g.row(master, d, "C", cents, "233", "zba", f"ZBA SWEEP FROM {acct['nick']}", category="Treasury", counterparty_name=acct["nick"]), d)
                else:  # master funds the deficit
                    add(acct, g.row(acct, d, "C", cents, "232", "zba", "ZBA FUNDING FROM MASTER", category="Treasury", counterparty_name=master["nick"]), d)
                    add(master, g.row(master, d, "D", cents, "532", "zba", f"ZBA FUNDING TO {acct['nick']}", category="Treasury", counterparty_name=acct["nick"]), d)
    flush()
    # ---------------- loan payment history ----------------
    loan_hist: dict[str, list[tuple[date, int]]] = {}
    for acct in accounts:
        if acct["category"] == "credit" and acct["subtype"] in ("term_loan", "equipment_loan", "commercial_mortgage", "revolver", "overdraft_line", "commercial_card"):
            for d in [x for x in bdays if x.day == 15 or (x.day in (16, 17) and False)][:14]:
                p = rng.randint(2000, 90000) * 100
                add(acct, g.row(acct, d, "C", p, "561", "loan", "LOAN PAYMENT - PRINCIPAL", category="Loan", rail_subtype=None), d)
                add(acct, g.row(acct, d, "C", p // 8, "557", "loan", "LOAN PAYMENT - INTEREST", category="Loan"), d)
    flush()
    # ---------------- coverage rows (every filter value shows results) ----------------
    nw = [a for a in accounts if a["ckey"].startswith("northwind") and not a["external"] and a["category"] not in ("credit",) and a["status"] == "open"]
    ext = [a for a in accounts if a["external"]]
    recent_days = bdays[-60:]
    pick = lambda: rng.choice(nw)  # noqa: E731
    pd = lambda: rng.choice(recent_days)  # noqa: E731

    def cov(**kw):  # noqa: ANN003, ANN202
        a = kw.pop("acct", None) or pick()
        d = kw.pop("d", None) or pd()
        dc = kw.pop("dc")
        add(a, g.row(a, d, dc, kw.pop("cents", rng.randint(50000, 900000)), kw.pop("bai"), kw.pop("rail"), kw.pop("desc"), kw.pop("status", "posted"), **kw), d)

    for bai, (rail, extra) in BAI_RAIL.items():
        grp, desc, dc = R.BAI2_CODES[bai]
        for _ in range(4):
            kw = dict(extra)
            if rail == "check_paid":
                num = g.check_no(pick()["id"])
                kw.update(check_number=num, image_front_key=f"chk-{num}", image_back_key=f"chkb-{num}", pp_status="matched")
            if rail == "lockbox":
                kw.update(lockbox_number=f"LB{rng.randint(1000, 9999)}", deposit_ticket=f"DT{rng.randint(10**5, 10**6)}")
            if rail == "return":
                kw.update(rail_subtype="R01")
            cov(dc=dc, bai=bai, rail=rail, desc=desc.upper(), counterparty_name=rng.choice(names.VENDORS + names.CUSTOMERS), **kw)
    for st in ("pending", "memo", "reversed", "returned", "held", "float", "rejected", "posted"):
        for _ in range(8):
            dc = rng.choice(["D", "C"])
            cov(dc=dc, bai="451" if dc == "D" else "142", rail="ach", desc=f"{st.upper()} ITEM COVERAGE", status=st, sec_code="CCD", counterparty_name=rng.choice(names.VENDORS),
                d=bdays[-1] if st in ("pending", "memo", "held") else pd(), float_days=1 if st == "float" else 0)
    for rail, _label in R.TXN_RAILS:
        for _ in range(6):
            dc = rng.choice(["D", "C"])
            bai = {"book": "201", "internal": "501", "ach": "142", "wire": "195", "intl_wire": "191", "rtp": "195", "fednow": "195", "check_paid": "475", "check_deposit": "174",
                   "rdc": "206", "branch_deposit": "180", "cash": "208", "atm": "513", "lockbox": "115", "card": "266", "loan": "555", "sweep": "533", "interest": "250", "fee": "661",
                   "fx": "320", "adjustment": "399", "return": "502", "zba": "532"}[rail]
            dc2 = R.BAI2_CODES[bai][2]
            cov(dc=dc2, bai=bai, rail=rail, desc=f"{_label.upper()} COVERAGE", counterparty_name=rng.choice(names.VENDORS))
            _ = dc
    for i, sec in enumerate(RAIL_SEC_CYCLE):
        for k in range(6):
            dc = "D" if k % 2 else "C"
            addenda = {"CCD+": "remittance", "CTX": "EDI820", "PPD+": "remittance", "COR": "none"}.get(sec, "none")
            cov(dc=dc, bai="451" if dc == "D" else "142", rail="ach", desc=f"ACH {sec} COVERAGE", sec_code=sec, rail_subtype=sec, addenda_type=addenda, same_day=int(k % 3 == 0),
                counterparty_name=rng.choice(names.CUSTOMERS), trace_number=g.trace(), ach_entry_desc=rng.choice(["PAYROLL", "TAX PYMT", "INV PYMT", "UTILITY"]),
                ach_company_name="COVERAGE CO", ach_company_id=f"1{rng.randint(10**8, 10**9 - 1)}")
    for typ, a_desc in (("TXP", "TAX PAYMENT"), ("DED", "CHILD SUPPORT")):
        for _ in range(6):
            cov(dc="D", bai="469", rail="ach", desc=f"ACH {a_desc}", sec_code="CCD+", rail_subtype="CCD+", addenda_type=typ, counterparty_name="Agency", ach_entry_desc="TAX PYMT" if typ == "TXP" else "CHILD SUPP",
                addenda_text=("TXP*941*94105*240930*T*1250000\\" if typ == "TXP" else "DED*CASE0012345*SMITH*241002*Y*36061*N\\"), trace_number=g.trace(), category="Tax" if typ == "TXP" else "Benefits")
    for wt in ("customer", "bank_to_bank", "drawdown", "return"):
        for _ in range(6):
            cov(dc="C" if wt == "return" else "D", bai="195" if wt == "return" else "495", rail="wire", desc=f"WIRE {wt.upper()} COVERAGE", rail_subtype=wt,
                imad=f"{today:%Y%m%d}MMQFMP{rng.randint(10**5, 10**6)}", counterparty_name=rng.choice(names.VENDORS))
    for net in ("rtp", "fednow"):
        for it in ("credit_transfer", "rfp_payment", "return"):
            for _ in range(4):
                cov(dc="C" if it != "return" else "D", bai="195", rail=net, desc=f"{net.upper()} {it.upper()}", rail_subtype=it, end_to_end_id=f"E2E{rng.randint(10**9, 10**10)}",
                    counterparty_name=rng.choice(names.CUSTOMERS))
    # checks: serial runs, stop-payment hits, image availability, pp status values
    chk_acct = next((a for a in nw if a["subtype"] == "cda"), pick())
    for i in range(30):
        num = str(70000 + i)
        d = pd()
        cov(acct=chk_acct, d=d, dc="D", bai="475", rail="check_paid", desc=f"CHECK PAID #{num}", check_number=num, image_front_key=f"chk-{num}", image_back_key=f"chkb-{num}",
            pp_status=["matched", "matched", "matched", "exception_paid", "exception_returned"][i % 5], stop_hit=int(i % 17 == 0), counterparty_name=rng.choice(names.VENDORS),
            check_issue_date=(d - timedelta(days=8)).isoformat(), check_paid_date=d.isoformat())
    # external accounts: every multi-bank source format
    for sf in ("mt940", "mt942", "bai2", "camt052", "camt053", "camt054"):
        for _ in range(8):
            a = rng.choice(ext) if ext else pick()
            d = pd()
            dc = rng.choice(["D", "C"])
            r, eff = g.row(a, d, dc, rng.randint(50000, 900000), "142" if dc == "C" else "451", "ach", f"EXTERNAL {sf.upper()} ENTRY", counterparty_name=rng.choice(names.VENDORS),
                           sec_code="CCD", file_received_date=(d + timedelta(days=1)).isoformat())
            r["source_format"] = sf
            add(a, (r, eff), d)
    # risk bands / flags / disputes / notes / recon / invoices / origination
    for band, (lo, hi) in {b[0]: (b[1], b[2]) for b in R.RISK_BANDS}.items():
        for _ in range(10):
            dc = rng.choice(["D", "C"])
            cov(dc=dc, bai="495" if dc == "D" else "195", rail="wire", desc=f"WIRE RISK {band.upper()}", risk_score=rng.randint(lo, hi), flagged=int(band in ("high", "critical")),
                counterparty_name=rng.choice(names.VENDORS), originated_in_portal=1, origination_channel="portal")
    flush(True)
    # post-process flags with SQL (cheap and keeps the generator simple)
    cur.execute("UPDATE \"transaction\" SET reconciled = 1 WHERE status = 'posted' AND posted_date < ? AND (rowid % 100) < 45", ((today - timedelta(days=30)).isoformat(),))
    cur.execute("UPDATE \"transaction\" SET reconciled = 1 WHERE status = 'posted' AND posted_date >= ? AND (rowid % 100) < 5", ((today - timedelta(days=30)).isoformat(),))
    cur.execute("UPDATE \"transaction\" SET dispute_open = 1 WHERE (rowid % 997) = 0 AND status = 'posted'")
    cur.execute("UPDATE \"transaction\" SET flagged = 1 WHERE (rowid % 613) = 0")
    cur.execute("UPDATE \"transaction\" SET matched_invoice = 'INV-' || substr(bank_ref, 2, 6) WHERE dc = 'C' AND rail IN ('ach','lockbox','wire') AND (rowid % 9) = 0 AND reconciled = 1")
    cur.execute("UPDATE \"transaction\" SET risk_score = (rowid * 37) % 700 WHERE risk_score IS NULL AND rail IN ('wire','intl_wire') AND (rowid % 5) = 0")
    cur.execute("UPDATE \"transaction\" SET risk_score = (rowid * 11) % 240 WHERE risk_score IS NULL AND (rowid % 40) = 0")
    ctx["txn_rows"] = total_rows
    # ---------------- today's intraday activity ----------------
    if today_is_bday:
        local = clock.bank_now()
        for acct in accounts:
            if acct["subtype"] in ("operating", "payroll", "concentration_master", "disbursement", "cda", "lockbox_wholesale", "zba_master") and rng.random() < (0.9 if acct["ckey"] == "northwind" else 0.7):
                ks, ws = kinds_cache.get(acct["id"], ([], []))
                for _ in range(rng.randint(2, 9 if scale >= 1 else 4)):
                    kind = rng.choices(ks, ws)[0]
                    rr = make_kind(g, acct, today, kind, size_map.get(acct["subtype"], 2) * (0.5 + rng.random()), rng.choices(["posted", "pending"], [8, 2])[0])
                    if rr:
                        h = rng.randint(7, max(8, local.hour))
                        ts = datetime(today.year, today.month, today.day, h, rng.randint(0, 59), rng.randint(0, 59), tzinfo=clock.tz).astimezone(timezone.utc)
                        rr[0]["posted_at"] = ts.strftime("%Y-%m-%dT%H:%M:%S.000Z")
                        add(acct, rr, today)
        flush(True)
    # ---------------- sparse 7-year history ----------------
    sparse_accts = [a for a in accounts if a["subtype"] in ("operating", "payroll", "disbursement", "concentration_master", "lockbox_wholesale", "cda") and a["status"] == "open"]
    sparse_accts = sparse_accts[: (60 if full else 8)]
    months_back = 72 if full else 30
    oldest = start - timedelta(days=1)
    sparse_rows = 0
    for acct in sparse_accts:
        kinds, weights = kinds_cache.get(acct["id"], (["ach_in", "check_paid"], [1, 1]))
        for m in range(1, months_back + 1):
            y = oldest.year + (oldest.month - m - 1) // 12
            mo = (oldest.month - m - 1) % 12 + 1
            for _ in range(5 if full else 3):
                d = date(y, mo, rng.randint(1, 28))
                if d.weekday() >= 5:
                    d -= timedelta(days=d.weekday() - 4)
                rr = make_kind(g, acct, d, rng.choices(kinds, weights)[0], size_map.get(acct["subtype"], 2))
                if rr:
                    rr[0]["reconciled"] = 1
                    batch.append(tuple(rr[0][c] for c in COLS))  # sparse rows do not feed the dense balance series
                    sparse_rows += 1
        flush()
    flush(True)
    ctx["txn_rows"] += sparse_rows
    # ---------------- balances: series, snapshots, current balances ----------------
    _balances(s, cur, rng, ctx, g, net_by_acct_day, bdays, last_bday, today, today_is_bday, full)
    # tags
    cur.executemany("INSERT OR IGNORE INTO transaction_tag (transaction_id, tag, company_id) VALUES (?,?,?)", g.tags)
    cur.execute("UPDATE \"transaction\" SET has_note = 1 WHERE (rowid % 211) = 0")
    notes = cur.execute("SELECT id, company_id FROM \"transaction\" WHERE has_note = 1 LIMIT 3000").fetchall()
    cur.executemany("INSERT INTO transaction_note (id, created_at, updated_at, version, company_id, transaction_id, author_id, body) VALUES (?,?,?,?,?,?,?,?)",
                    [(uuid7(), f"{today.isoformat()}T12:00:00.000Z", f"{today.isoformat()}T12:00:00.000Z", 1, cid, tid, ctx["W"]["users"][("northwind", "treasurer1")],
                      rng.choice(["Matched to PO", "Confirm with vendor", "Allocated to project 24-118", "Query sent to bank", "Reclass to Q4"])) for tid, cid in notes
                     ])
    cur.close()
    _fts_setup(s)


def _fts_exists(cur) -> bool:  # noqa: ANN001
    return bool(cur.execute("SELECT 1 FROM sqlite_master WHERE name='txn_ai'").fetchone())


def _fts_setup(s: Session) -> None:
    s.execute(text("DROP TRIGGER IF EXISTS txn_ai"))
    s.execute(text("DROP TRIGGER IF EXISTS txn_ad"))
    s.execute(text("DROP TRIGGER IF EXISTS txn_au"))
    s.execute(text("INSERT INTO txn_fts(txn_fts) VALUES('rebuild')"))
    for stmt in FTS_TRIGGERS:
        s.execute(text(stmt))


FTS_TRIGGERS = [
    """CREATE TRIGGER txn_ai AFTER INSERT ON "transaction" BEGIN
         INSERT INTO txn_fts(rowid, description, counterparty_name, addenda_text, remittance_text)
         VALUES (new.rowid, new.description, new.counterparty_name, new.addenda_text, new.remittance_text); END""",
    """CREATE TRIGGER txn_ad AFTER DELETE ON "transaction" BEGIN
         INSERT INTO txn_fts(txn_fts, rowid, description, counterparty_name, addenda_text, remittance_text)
         VALUES ('delete', old.rowid, old.description, old.counterparty_name, old.addenda_text, old.remittance_text); END""",
    """CREATE TRIGGER txn_au AFTER UPDATE ON "transaction" BEGIN
         INSERT INTO txn_fts(txn_fts, rowid, description, counterparty_name, addenda_text, remittance_text)
         VALUES ('delete', old.rowid, old.description, old.counterparty_name, old.addenda_text, old.remittance_text);
         INSERT INTO txn_fts(rowid, description, counterparty_name, addenda_text, remittance_text)
         VALUES (new.rowid, new.description, new.counterparty_name, new.addenda_text, new.remittance_text); END""",
]


def _balances(s, cur, rng, ctx, g, nets, bdays, last_bday, today, today_is_bday, full) -> None:  # noqa: ANN001, C901
    """Closing-balance series per account tied to the transactions, month-end back-casting for 7 years, statements, AccountBalance."""
    accounts = ctx["accounts"]
    snap_rows: list[tuple] = []
    stmt_rows: list[tuple] = []
    bal_rows: list[tuple] = []
    mid = g.mid
    months_hist = 84 if full else 24
    hist_days = [d for d in bdays if d < today]
    first = bdays[0]
    # month-end dates for older history
    def month_end(y: int, m: int) -> date:
        return (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))

    loans = {a["id"] for a in accounts if a["category"] == "credit"}
    for acct in accounts:
        aid = acct["id"]
        n = nets.get(aid, {})
        # cumulative over business days
        cum, running, minimum = {}, 0, 0
        for d in hist_days:
            running += n.get(d, 0)
            cum[d] = running
            minimum = min(minimum, running)
        sub = acct["subtype"]
        if aid in loans:
            principal = rng.randint(250_000, 6_000_000) * BIG
            b0 = -(principal + running)  # ledger stays negative; payments reduce it
            if sub in ("overdraft_line",):
                b0 = -rng.randint(0, 80000) * BIG - running
            if sub == "letter_of_credit":
                b0 = -rng.randint(100000, 900000) * BIG - running
        elif sub == "zba_sub":
            b0 = 0
        elif sub == "target_balance_sub":
            b0 = (acct["target"] or 0) * BIG
        else:
            size = {"operating": 400_000, "concentration_master": 3_000_000, "zba_master": 1_500_000, "disbursement": 150_000, "payroll": 300_000, "cda": 90_000,
                    "lockbox_wholesale": 80_000, "lockbox_retail": 50_000}.get(sub, 25_000 if acct["category"] in ("fiduciary", "savings_investment") else 12_000)
            if acct["ckey"] == "maple":
                size = 6_000
            if acct["category"] == "savings_investment":
                size *= 6
            buf = int(size * (0.4 + rng.random() * 2.2)) * BIG
            b0 = -minimum + buf
            if rng.random() < 0.012 and acct["status"] == "open" and sub not in ("zba_master", "concentration_master"):
                b0 = -minimum - rng.randint(500, 40000) * BIG  # a few overdrawn accounts for the exceptions view
            if acct["status"] in ("dormant", "closed", "frozen"):
                b0 = max(b0, 0)
        # daily closing series (ledger code 015)
        closing: dict[date, int] = {d: b0 + cum[d] for d in hist_days}
        for d in hist_days:
            snap_rows.append((aid, d.isoformat(), "015", closing[d], "core"))
        # month-end 045 (closing available ~ ledger) + older history back-cast
        me_series: dict[tuple[int, int], int] = {}
        for d in hist_days:
            me_series[(d.year, d.month)] = closing[d]
        cur_bal = b0
        y, m = first.year, first.month
        older = cur_bal
        for k in range(1, months_hist + 1):
            m -= 1
            if m == 0:
                m, y = 12, y - 1
            drift = rng.gauss(0.004, 0.06)
            older = int(older / (1 + drift)) if older > 0 else int(older * (1 + drift))
            if sub == "zba_sub":
                older = 0
            elif sub not in ("zba_sub",) and older == 0:
                older = rng.randint(1000, 90000) * BIG
            me_series.setdefault((y, m), older)
        for (yy, mm), val in me_series.items():
            me = month_end(yy, mm)
            if me > today:
                continue
            snap_rows.append((aid, me.isoformat(), "045", val, "core"))
            if me < first:
                snap_rows.append((aid, me.isoformat(), "015", val, "core"))
        # statements: monthly for months_hist months (ledger opening/closing)
        keys = sorted(me_series)
        for i, (yy, mm) in enumerate(keys):
            me = month_end(yy, mm)
            if me >= today.replace(day=1):
                continue
            prev = me_series.get(keys[i - 1], me_series[(yy, mm)]) if i > 0 else me_series[(yy, mm)]
            stmt_rows.append((uuid7(), acct["company_id"], aid, date(yy, mm, 1).isoformat(), me.isoformat(), "monthly", prev, me_series[(yy, mm)],
                              f"statements/{acct['company_id'][:8]}/{aid}/{yy}-{mm:02d}.pdf", f"{me.isoformat()}T00:00:00.000Z"))
        # current balances
        cur_closing = closing[last_bday] if last_bday in closing else b0
        today_net = n.get(today, 0) if today_is_bday else 0
        ledger = cur_closing + today_net
        flt1 = flt2 = 0
        if sub in ("deposit_only", "lockbox_retail", "operating", "small_business_checking", "commercial_checking") and acct["status"] == "open" and rng.random() < 0.5:
            flt1 = int(max(ledger, 0) * rng.uniform(0.0, 0.03))
            flt2 = int(max(ledger, 0) * rng.uniform(0.0, 0.01))
        hold = int(max(ledger, 0) * rng.uniform(0, 0.01)) if rng.random() < 0.08 else 0
        avail = ledger - flt1 - flt2 - hold
        coll = ledger - flt1 - flt2
        month_vals = [closing[d] for d in hist_days if d.month == today.month and d.year == today.year]
        year_vals = [closing[d] for d in hist_days if d.year == today.year]
        avg_m = int(sum(month_vals) / len(month_vals)) if month_vals else ledger
        avg_y = int(sum(year_vals) / len(year_vals)) if year_vals else ledger
        ccy = acct["currency"]
        rate = mid.get(ccy, 1.0)
        cda_first = cda_second = 0
        if sub == "cda":
            cda_first = rng.randint(20000, 400000) * BIG
            cda_second = rng.randint(5000, 150000) * BIG
        cda_total = cda_first + cda_second
        funding = max(0, cda_total - max(avail, 0)) if sub == "cda" else 0
        now_iso = clock.now().strftime("%Y-%m-%dT%H:%M:%S.000Z")
        bal_rows.append((aid, acct["company_id"], cur_closing, cur_closing, ledger, avail, coll, cur_closing, cur_closing - 0, flt1, flt2, flt1 + flt2, hold,
                         int(max(ledger, 0) * 0.00003) if sub in R_INTEREST else 0, avg_m, avg_m - flt1, avg_y, avg_y - flt1, cda_first, cda_second, cda_total, funding,
                         int(ledger * rate), int(avail * rate), now_iso, last_bday.isoformat(), acct["source"] if acct["external"] else "core"))
    cur.executemany("INSERT OR REPLACE INTO balance_snapshot (account_id, as_of, balance_type_code, amount, source) VALUES (?,?,?,?,?)", snap_rows)
    cur.executemany("INSERT INTO statement (id, company_id, account_id, period_start, period_end, kind, opening_balance, closing_balance, file_key, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)", stmt_rows)
    cur.executemany("""INSERT INTO account_balance (account_id, company_id, opening_ledger, closing_ledger, current_ledger, current_available, collected, opening_available,
                       closing_available, float_1day, float_2plus, total_float, hold_amount, interest_accrued, avg_ledger_mtd, avg_collected_mtd, avg_ledger_ytd, avg_collected_ytd,
                       cda_first_presentment, cda_second_presentment, cda_total_presentment, cda_funding_requirement, base_current_ledger, base_current_available, as_of,
                       prior_day_date, source) VALUES (""" + ",".join("?" * 27) + ")", bal_rows)
    # last_activity_date / refreshed
    cur.execute("""UPDATE account SET last_activity_date = (SELECT MAX(posted_date) FROM "transaction" t WHERE t.account_id = account.id AND t.status = 'posted'),
                   last_refreshed_at = ?""", (clock.now().strftime("%Y-%m-%dT%H:%M:%S.000Z"),))
    ctx["balance_rows"] = len(bal_rows)
    ctx["last_bday"] = last_bday
    ctx["bdays"] = bdays


R_INTEREST = {"interest_checking", "business_savings", "mmda", "time_deposit", "ecr", "personal_savings", "sweep_investment_mmf", "repo_sweep", "escrow", "iolta", "trust", "public_funds"}
