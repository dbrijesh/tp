"""Seed payees, approved banks, templates, recurring series, FX deals, RfPs and ~5,000 historical payments (SPEC 11).
Every PAY-23 type node and every payment status has seeded rows. Completed payments also register ledger transactions for the history seeder."""
from __future__ import annotations

import random
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import registries as R
from app.core import security
from app.core.clock import clock
from app.core.holidays_gen import holidays_for
from app.core.types import utcnow, uuid7
from app.formats import iso20022 as iso
from app.formats import nacha, validators
from app.models.accounts import Account
from app.models.comms import Alert
from app.models.identity import Company, LegalEntity, User
from app.models.ops import ApprovalAction, ApprovalRequest
from app.models.payments import (ApprovedBank, BankDirectory, FileImport, FxDeal, Payee, PayeeAccount, Payment, PaymentAddenda, PaymentBatch, PaymentEvent, PaymentTemplate,
                                 RecurringSeries, RfpRequest, TemplateGroup, TemplateGroupMember)
from app.seed import ref_data
from app.simulators import names
from app.simulators.fx import rates

SEED_FILES = Path(__file__).resolve().parents[3] / "seed" / "files"
COMPANY_PAYEES = {"northwind": 150, "greenfield": 40, "harbor": 25, "maple": 8, "riverton": 20}
COMPANY_PAYMENTS = {"northwind": 3000, "greenfield": 800, "harbor": 400, "maple": 100, "riverton": 700}


def _iso(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


CHAIN = ["DRAFT", "PENDING_APPROVAL", "APPROVED", "SCREENING", "VALIDATING", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED"]


def chain_for(status: str, rail: str, sep_release: bool) -> list[str]:
    base = list(CHAIN)
    if rail == "book":
        base = [s for s in base if s != "ACKNOWLEDGED"]
    if sep_release:
        base.insert(3, "PENDING_RELEASE")
    if status in base:
        return base[: base.index(status) + 1]
    if status == "REJECTED_BY_APPROVER":
        return ["DRAFT", "PENDING_APPROVAL", "REJECTED_BY_APPROVER"]
    if status == "CANCELLED":
        return ["DRAFT", "PENDING_APPROVAL", "CANCELLED"]
    if status == "EXPIRED":
        return ["DRAFT", "PENDING_APPROVAL", "EXPIRED"]
    if status == "SCHEDULED":
        return ["DRAFT", "PENDING_APPROVAL", "APPROVED", "SCHEDULED"]
    if status == "ON_HOLD":
        return ["DRAFT", "PENDING_APPROVAL", "APPROVED", "SCREENING", "ON_HOLD"]
    if status == "FORMAT_REJECTED":
        return base[: base.index("VALIDATING") + 1] + ["FORMAT_REJECTED"]
    if status == "REJECTED_BY_BANK":
        return base[: base.index("TRANSMITTED") + 1] + ["REJECTED_BY_BANK"]
    if status in ("RETURNED", "REVERSED", "RECALLED"):
        return base + [status] if status != "RECALLED" else base[: base.index("TRANSMITTED") + 1] + ["RECALLED"]
    return ["DRAFT", status] if status != "DRAFT" else ["DRAFT"]


REASONS = {"PENDING_APPROVAL": "Submitted", "APPROVED": "Fully approved", "PENDING_RELEASE": "Waiting for release", "SCREENING": "Sanctions and fraud screening", "VALIDATING": "Checking the message format",
           "AWAITING_TRANSMISSION": "Message validated", "TRANSMITTED": "Sent to the payment network", "ACKNOWLEDGED": "Acknowledged by the network", "COMPLETED": "Completed",
           "SCHEDULED": "Scheduled for the value date", "REJECTED_BY_APPROVER": "Rejected by approver", "CANCELLED": "Cancelled by user", "EXPIRED": "Not fully approved before the cut-off",
           "RETURNED": "Returned by the receiving bank", "REVERSED": "Reversed within the ACH window", "RECALLED": "Recall accepted", "FORMAT_REJECTED": "Message failed format checks",
           "REJECTED_BY_BANK": "Rejected by the payment hub", "ON_HOLD": "Held for review", "DRAFT": "Created"}


def seed_payments(s: Session, rng: random.Random, ctx: dict) -> None:  # noqa: C901
    W, accounts, scale = ctx["W"], ctx["accounts"], ctx["scale"]
    full = scale >= 1
    today = clock.today()
    now = utcnow()
    hol = {d for d, _ in holidays_for("USD-FED", range(today.year - 2, today.year + 1))}
    bdays = [today - timedelta(days=i) for i in range(1, 400 if full else 80) if (today - timedelta(days=i)).weekday() < 5 and (today - timedelta(days=i)).isoformat() not in hol]
    aba_dir = [b.identifier for b in s.scalars(select(BankDirectory).where(BankDirectory.type == "aba", BankDirectory.ach_participant.is_(True), BankDirectory.wire_participant.is_(True)).limit(200))]
    rtp_dir = [b.identifier for b in s.scalars(select(BankDirectory).where(BankDirectory.type == "aba", BankDirectory.rtp_participant.is_(True), BankDirectory.fednow_participant.is_(True)).limit(60))]
    bic_dir = {}
    for b in s.scalars(select(BankDirectory).where(BankDirectory.type == "bic")):
        bic_dir.setdefault(b.country, []).append(b)
    all_acc_by_co: dict[str, list[dict]] = {}
    for a in accounts:
        all_acc_by_co.setdefault(a["ckey"], []).append(a)
    ctx["payment_txns"] = []
    stats = {"payees": 0, "payments": 0}

    def users_of(ckey: str, prefix: str) -> list[str]:
        return [uid for (ck, login), uid in W["users"].items() if ck == ckey and login.startswith(prefix)]

    def make_account(rng_, country: str, kind: str) -> dict:
        num = f"{rng_.randint(10**8, 10**10 - 1)}"
        d: dict = {"account_number": num, "bank_country": country, "currency": "USD"}
        if country == "US":
            d["routing_number"] = rng_.choice(aba_dir)
            d["bank_name"] = s.scalar(select(BankDirectory.name).where(BankDirectory.identifier == d["routing_number"], BankDirectory.type == "aba"))
        else:
            cands = bic_dir.get(country) or bic_dir.get("GB")
            b = rng_.choice(cands)
            d["bic"] = b.identifier
            d["bank_name"] = b.name
            if country in validators.IBAN_COUNTRIES:
                bban = {"GB": "DEMO" + f"{rng_.randint(0, 10**14 - 1):014d}", "DE": f"{rng_.randint(0, 10**18 - 1):018d}", "FR": f"{rng_.randint(0, 10**23 - 1):023d}", "NL": "DEMO" + f"{rng_.randint(0, 10**10 - 1):010d}",
                        "ES": f"{rng_.randint(0, 10**20 - 1):020d}", "IT": "X" + f"{rng_.randint(0, 10**22 - 1):022d}", "CH": f"{rng_.randint(0, 10**17 - 1):017d}", "IE": "DEMO" + f"{rng_.randint(0, 10**14 - 1):014d}",
                        "BE": f"{rng_.randint(0, 10**12 - 1):012d}"}.get(country)
                if bban:
                    d["iban"] = validators.iban_make(country, bban)
                    d["account_number"] = d["iban"]
            else:
                d["local_clearing_code"] = {"IN": "DEMO0001234", "CN": f"{rng_.randint(10**11, 10**12 - 1)}", "JP": f"{rng_.randint(10**6, 10**7 - 1)}", "AU": f"{rng_.randint(10**5, 10**6 - 1)}",
                                            "MX": f"{rng_.randint(10**17, 10**18 - 1)}", "CA": f"{rng_.randint(10000, 99999)}-{rng_.randint(100, 999)}", "SG": f"{rng_.randint(10**6, 10**7 - 1)}"}.get(country)
        return d

    payees: dict[str, list[dict]] = {}
    # ---------------------------------------------------------------- payees, approved banks
    for ckey, n_payees in COMPANY_PAYEES.items():
        cid = W["companies"][ckey]
        n_payees = n_payees if full else max(12, n_payees // 5)
        approved: set[str] = set()
        out: list[dict] = []
        for i in range(n_payees):
            r = rng.random()
            consumer = r < 0.22 and ckey != "harbor" or (ckey == "riverton" and r < 0.3)
            intl = (not consumer) and rng.random() < (0.3 if ckey in ("northwind", "greenfield") else 0.04)
            if intl:
                nm, country = rng.choice(names.PAYEES_INTL)
                nm = f"{nm}" if i < len(names.PAYEES_INTL) else f"{nm.split()[0]} {rng.choice(['Trading', 'Holdings', 'Industries', 'Logistics', 'Components'])}"
            elif consumer:
                nm, country = names.person(rng), "US"
            else:
                nm, country = (names.VENDORS + names.CUSTOMERS)[i % 70] + (f" {i // 70 + 1}" if i >= 70 else ""), "US"
            ba = make_account(rng, country, "intl" if intl else "us")
            rails = ["ach_credit", "ach_debit"] if consumer else (["wire_intl"] if intl else ["ach_credit", "ach_debit", "wire_domestic", "book"] + (["instant"] if rng.random() < 0.4 else []))
            if not intl and rng.random() < 0.5 and rtp_dir:
                ba["routing_number"] = rng.choice(rtp_dir)
                ba["bank_name"] = s.scalar(select(BankDirectory.name).where(BankDirectory.identifier == ba["routing_number"], BankDirectory.type == "aba"))
                rails.append("instant")
            status = "active"
            p = Payee(id=uuid7(), company_id=cid, name=nm, type="consumer" if consumer else "business", address_json={"line1": f"{rng.randint(1, 999)} {rng.choice(['Main', 'Oak', 'Market', 'Harbor', 'Park'])} St",
                                                                                                                  "city": rng.choice(["Boston", "Austin", "Denver", "Seattle", "Chicago", "London", "Frankfurt", "Mumbai", "Singapore", "Toronto"]),
                                                                                                                  "country": country}, email=f"ap@{nm.split()[0].lower()}.example", status=status, tags_json=rng.sample(["supplier", "contractor", "utility", "tax", "employee", "customer-refund"], k=1),
                      country=country, default_rail=rails[0], verification_json={"result": "match", "name_score": 100, "at": now.isoformat()}, created_by=W["users"][(ckey, "init1" if ckey != "maple" else "owner1")],
                      screening_status="clear")
            s.add(p)
            s.flush()
            acct = PayeeAccount(id=uuid7(), company_id=cid, payee_id=p.id, rail_set=sorted(set(rails)), account_number_enc=security.encrypt(ba["account_number"]), last4=ba["account_number"][-4:],
                                routing_number=ba.get("routing_number"), bic=ba.get("bic"), iban=ba.get("iban"), local_clearing_code=ba.get("local_clearing_code"), bank_name=ba.get("bank_name"),
                                bank_country=country, currency="USD" if country == "US" else rng.choice(R.CURRENCIES[1:]), account_type="checking")
            s.add(acct)
            ident = ba.get("routing_number") or ba.get("bic")
            if ident and ident not in approved:
                approved.add(ident)
                s.add(ApprovedBank(id=uuid7(), company_id=cid, bank_identifier=ident, identifier_type="aba" if ba.get("routing_number") else "bic", bank_name=ba.get("bank_name"), status="active"))
            out.append({"id": p.id, "name": nm, "type": p.type, "country": country, "acct_id": acct.id, "acct": ba, "rails": rails, "ckey": ckey, "intl": intl, "ccy": acct.currency})
        # specific demo payees
        ua = users_of(ckey, "treasurer")[:1] or users_of(ckey, "owner")[:1]
        extras = []
        if ckey == "northwind":
            extras = [("Newly Added Supplies Ltd", "pending_approval", None), ("Bankdetails Changed Corp", "active", utcnow() + timedelta(hours=18)), ("Suspended Vendor LLC", "suspended", None),
                      ("Smyth Holdings (verification mismatch)", "active", None)] + [(nm, "active", None) for nm in ref_data.NEAR_MATCH_PAYEES]
        for nm, st, cool in extras:
            ba = make_account(rng, "US", "us")
            p = Payee(id=uuid7(), company_id=cid, name=nm, type="business", address_json={"line1": "1 Demo Street", "city": "Boston"}, email="ap@demo.example", status=st, cool_off_until=cool,
                      tags_json=["demo"], country="US", default_rail="ach_credit", screening_status="hit" if nm in ref_data.NEAR_MATCH_PAYEES[:2] else "clear",
                      verification_json={"result": "no_match" if "mismatch" in nm else "match", "name_score": 40 if "mismatch" in nm else 100, "reason": "Name does not match the account holder." if "mismatch" in nm else None, "at": now.isoformat()},
                      created_by=W["users"][(ckey, "init1")])
            s.add(p)
            s.flush()
            acct = PayeeAccount(id=uuid7(), company_id=cid, payee_id=p.id, rail_set=["ach_credit", "wire_domestic"], account_number_enc=security.encrypt(ba["account_number"]), last4=ba["account_number"][-4:],
                                routing_number=ba["routing_number"], bank_name=ba["bank_name"], bank_country="US", currency="USD")
            s.add(acct)
            out.append({"id": p.id, "name": nm, "type": "business", "country": "US", "acct_id": acct.id, "acct": ba, "rails": ["ach_credit", "wire_domestic"], "ckey": ckey, "intl": False, "ccy": "USD", "special": st})
        # one pending bank approval for Northwind (first-time setup for a new bank)
        if ckey == "northwind":
            nb = next(a for a in aba_dir if a not in approved)
            s.add(ApprovedBank(id=uuid7(), company_id=cid, bank_identifier=nb, identifier_type="aba", bank_name=s.scalar(select(BankDirectory.name).where(BankDirectory.identifier == nb)), status="pending"))
        payees[ckey] = out
        stats["payees"] += len(out)
    s.flush()
    ctx["payees"] = payees
    # ---------------------------------------------------------------- templates & groups
    templates: dict[str, list[PaymentTemplate]] = {}
    tmpl_specs = [("wire_domestic", "wire_domestic", "customer_transfer", "standard", None), ("wire_intl", "wire_intl", "usd_wire", "mt103_pacs008", None), ("ach_ccd", "ach_credit", "corporate", "ccd", "CCD"),
                  ("ach_ppd", "ach_credit", "payroll", "ppd_direct_deposit", "PPD"), ("ach_ctx", "ach_credit", "corporate", "ctx", "CTX"), ("ach_iat", "ach_credit", "international_ach", "iat", "IAT"),
                  ("tax", "ach_credit", "tax", "federal", "CCD+"), ("tax", "ach_credit", "tax", "state", "CCD+"), ("child_support", "ach_credit", "child_support", "ded", "CCD+"),
                  ("rtp", "instant", "rtp", "credit_transfer", None), ("fednow", "instant", "fednow", "credit_transfer", None)]
    for ckey in COMPANY_PAYEES:
        cid = W["companies"][ckey]
        ops = [a for a in all_acc_by_co.get(ckey, []) if a["subtype"] in ("operating", "payroll", "disbursement", "commercial_checking", "small_business_checking") and a["currency"] == "USD" and a["status"] == "open"]
        if not ops:
            continue
        n = {"northwind": 40, "greenfield": 12, "harbor": 8, "maple": 3, "riverton": 10}[ckey] if full else 8
        templates[ckey] = []
        for i in range(n):
            ttype, rail, ptype, sub, sec = tmpl_specs[i % len(tmpl_specs)]
            if ckey == "maple" and rail not in ("ach_credit", "wire_domestic"):
                ttype, rail, ptype, sub, sec = "ach_ccd", "ach_credit", "corporate", "ccd", "CCD"
            cand = [p for p in payees[ckey] if rail in p["rails"] or (rail == "instant" and "instant" in p["rails"])]
            if ptype == "payroll":
                cand = [p for p in cand if p["type"] == "consumer"] or cand
            elif rail in ("ach_credit",) and ptype in ("corporate", "tax", "child_support"):
                cand = [p for p in cand if p["type"] == "business"] or cand
            if not cand:
                continue
            py = cand[(i * 7) % len(cand)]
            payload: dict = {"remittance_text": f"{ptype.replace('_', ' ').title()} {i + 1}"}
            if ptype == "tax":
                payload["addenda"] = {"taxpayer_id": "123456789", "tax_type_code": "94105", "period_end": (today.replace(day=1) - timedelta(days=1)).isoformat(), "amounts": []}
            if ptype == "child_support":
                payload["addenda"] = {"case_id": f"CASE{rng.randint(10**6, 10**7)}", "employee_name": py["name"], "pay_date": today.isoformat(), "fips_code": "36061", "medical_support": False}
            if sub == "ctx":
                payload["addenda"] = {"invoices": [{"invoice": "INV-1001", "amount": "1500.00"}]}
            if rail == "wire_intl":
                payload["charges"] = "SHA"
                if py["intl"]:
                    payload["purpose_code"] = "GDDS"
            mode = "repetitive" if i % 3 else "semi_repetitive"
            ed = ["amount", "value_date"] if mode == "repetitive" else ["amount", "value_date", "remittance_text", "purpose_code", "customer_reference"]
            st = "active"
            if i == 5:
                st = "pending_approval"
            elif i == 11:
                st = "suspended"
            t = PaymentTemplate(id=uuid7(), company_id=cid, name=f"{ptype.replace('_', ' ').title()} - {py['name'][:28]}", template_type=ttype, rail=rail, payment_type=ptype, payment_subtype=sub, sec_code=sec, mode=mode,
                                editable_fields=ed, status=st, debit_account_id=ops[i % len(ops)]["id"], payee_id=py["id"], payload_json=payload, created_by=W["users"][(ckey, "init1" if ckey != "maple" else "owner1")],
                                last_used_at=now - timedelta(days=rng.randint(1, 60)) if i % 4 else None)
            s.add(t)
            templates[ckey].append(t)
        s.flush()
        if ckey in ("northwind", "greenfield", "riverton"):
            pay_t = [t for t in templates[ckey] if t.payment_type == "payroll" and t.status == "active"][:5]
            if pay_t:
                g = TemplateGroup(id=uuid7(), company_id=cid, name="Biweekly payroll", description="Payroll set run every second Friday", created_by=W["users"][(ckey, "init1")])
                s.add(g)
                s.flush()
                for t in pay_t:
                    s.add(TemplateGroupMember(group_id=g.id, template_id=t.id))
    s.flush()
    ctx["templates"] = templates
    # ---------------------------------------------------------------- recurring series
    series_ids: dict[str, list[str]] = {}
    for ckey, cnt in (("northwind", 4), ("greenfield", 2), ("harbor", 1), ("maple", 1), ("riverton", 2)):
        ops = [a for a in all_acc_by_co.get(ckey, []) if a["subtype"] in ("operating", "disbursement", "commercial_checking", "small_business_checking") and a["currency"] == "USD" and a["status"] == "open"]
        biz = [p for p in payees.get(ckey, []) if p["type"] == "business" and not p["intl"] and "ach_credit" in p["rails"]]
        if not ops or not biz:
            continue
        for i in range(cnt):
            py = biz[i % len(biz)]
            freq = ["monthly_day", "weekly", "monthly_last_business", "biweekly"][i % 4]
            pay = {"rail": "ach_credit", "payment_type": "corporate", "payment_subtype": "ccd", "debit_account_id": ops[i % len(ops)]["id"], "payee_id": py["id"], "amount": str(rng.choice([1500, 2500, 4200, 9800])),
                   "remittance_text": f"Recurring {freq.replace('_', ' ')}", "entry_mode": "recurring", "_auto_approve": i == 0}
            from app.domain.payments.templates_router import occurrences

            sched = {"frequency": freq, "start": (today - timedelta(days=60)).isoformat(), "day": 1 + (i * 7) % 28, "holiday_rule": "after"}
            nxt = occurrences(sched, {"type": "never"}, today, today + timedelta(days=60))
            rs = RecurringSeries(id=uuid7(), company_id=W["companies"][ckey], kind="payment", name=f"{py['name'][:24]} {freq.replace('_', ' ')}", schedule_json=sched, end_rule_json={"type": "never"},
                                 next_run_date=nxt[0].isoformat() if nxt else None, status="active", auto_approve=(i == 0), template_payload_json=pay, generated_count=rng.randint(3, 9), lead_days=3,
                                 created_by=W["users"][(ckey, "init1" if ckey != "maple" else "owner1")])
            s.add(rs)
            series_ids.setdefault(ckey, []).append(rs.id)
    s.flush()
    # ---------------------------------------------------------------- FX deals and RfPs
    fx_deals: dict[str, list[str]] = {}
    for ckey in ("northwind", "greenfield"):
        for i, (ccy, tenor, months) in enumerate((("EUR", "3M", 3), ("GBP", "1M", 1), ("INR", "6M", 6), ("JPY", "1M", 1))):
            rate = Decimal(str(round(1 / rates.mid[ccy] * (1 - 0.0025), 6)))
            amt = Decimal(rng.choice([250000, 500000, 750000]))
            d = FxDeal(id=uuid7(), company_id=W["companies"][ckey], deal_reference=f"FX-{today.year}-{(len(fx_deals.get(ckey, [])) + 1):05d}-{ckey[:2].upper()}", pair=f"{ccy}/USD", buy_currency=ccy, sell_currency="USD",
                       buy_amount=amt * (80 if ccy == "INR" else 150 if ccy == "JPY" else 1), sell_amount=amt * Decimal("1.0"), rate=rate, tenor=tenor, trade_date=(today - timedelta(days=10)).isoformat(),
                       value_date=(today + timedelta(days=30 * months)).isoformat(), status="open", created_by=W["users"][(ckey, "treasurer1")])
            s.add(d)
            fx_deals.setdefault(ckey, []).append(d.id)
    s.flush()
    nw_acc = [a for a in all_acc_by_co["northwind"] if a["subtype"] == "operating" and a["currency"] == "USD"]
    for i, nm in enumerate(["Aurora Retail Group", "Cascade Foods Inc", "Metro Transit Authority", "Willow Creek Resorts"]):
        s.add(RfpRequest(id=uuid7(), company_id=W["companies"]["northwind"], direction="IN" if i % 2 == 0 else "OUT", network="RTP" if i % 2 == 0 else "FedNow", counterparty_name=nm, account_id=nw_acc[0]["id"],
                         amount=Decimal(rng.choice([1250, 8400, 23000, 61000])), message=f"Invoice {rng.randint(10000, 99999)}", expires_at=now + timedelta(hours=18), status="pending",
                         reference=f"RFP-{uuid7()[-8:].upper()}", details_json={"routing_number": rng.choice(rtp_dir or aba_dir), "account_number": f"{rng.randint(10**8, 10**9)}", "bank_name": "Counterparty bank"},
                         created_by=W["users"][("northwind", "init1")]))
    for i, st in enumerate(("paid", "declined", "expired")):
        s.add(RfpRequest(id=uuid7(), company_id=W["companies"]["northwind"], direction="IN", network="RTP", counterparty_name=names.CUSTOMERS[i + 5], account_id=nw_acc[0]["id"], amount=Decimal(rng.randint(500, 9000)),
                         message="Past request", expires_at=now - timedelta(days=i + 2), status=st, reference=f"RFP-{uuid7()[-8:].upper()}", created_by=W["users"][("northwind", "init1")]))
    # ---------------------------------------------------------------- payments
    plan = _payment_plan(rng, ctx, payees, templates, series_ids, fx_deals, bdays, today, now, full, all_acc_by_co, W)
    plan.sort(key=lambda x: x["created_at"])
    counter = 0
    batches: dict[str, PaymentBatch] = {}
    pending_reqs = []
    for spec in plan:
        counter += 1
        ref = f"PAY-{spec['created_at'].year}-{counter:06d}"
        p = _build_payment(s, spec, ref, rng, W, now)
        stats["payments"] += 1
        if spec.get("batch_key"):
            b = batches.get(spec["batch_key"])
            if b is None:
                b = PaymentBatch(id=uuid7(), company_id=p.company_id, name=spec["batch_name"], rail=p.rail, type=p.payment_type, count=0, total=Decimal(0), currency="USD", status="COMPLETED", batch_number=f"{len(batches) + 1:03d}",
                                 created_by=p.created_by)
                s.add(b)
                batches[spec["batch_key"]] = b
            b.count += 1
            b.total += p.base_amount or p.amount
            p.batch_id = b.id
            p.entry_mode = "batch" if p.entry_mode == "single" else p.entry_mode
        if p.status == "PENDING_APPROVAL" and not spec.get("no_request"):
            pending_reqs.append(p)
    s.flush()
    for p in pending_reqs:
        approvers = [u for (ck, login), u in W["users"].items() if ck in [k for k, v in W["companies"].items() if v == p.company_id] and (login.startswith("appr") or login.startswith("treasurer") or login == "cfo1")]
        elig = [u for u in approvers if u != p.created_by]
        two_levels = (p.base_amount or 0) >= 250000 and p.rail == "wire_intl"
        levels = [{"index": 0, "name": "Approvers", "k": 2 if two_levels else 1, "eligible": elig[:6], "approvals": [], "done": False}]
        if p.base_amount and p.base_amount >= 1_000_000:
            cfo = W["users"].get(("northwind", "cfo1"))
            levels = [{"index": 0, "name": "Treasury Manager", "k": 1, "eligible": [u for u in elig if u.__class__ is str][:3], "approvals": [], "done": False},
                      {"index": 1, "name": "CFO", "k": 1, "eligible": [cfo] if cfo else elig[:1], "approvals": [], "done": False}]
        s.add(ApprovalRequest(id=uuid7(), company_id=p.company_id, object_type="payment", object_id=p.id, levels_json=levels, current_level=0, status="pending",
                              summary=f"{p.reference}: {p.amount:,.2f} {p.currency} to {p.payee_name}", amount=p.base_amount, currency="USD", initiator_id=p.created_by))
        p.approvals_required = sum(lv["k"] for lv in levels)
        p.approvals_done = 0
    s.flush()
    # a payee that has been paid before is no longer "new" (drives the new-payee approval rules)
    last_paid = dict(s.execute(select(Payment.payee_id, func.max(Payment.completed_at)).where(Payment.status == "COMPLETED", Payment.payee_id.is_not(None)).group_by(Payment.payee_id)).all())
    for pid, when in last_paid.items():
        pe = s.get(Payee, pid)
        if pe is not None and when is not None:
            pe.last_paid_at = when
    _sample_files(s, ctx, payees, aba_dir, W, rng, today)
    ctx["payment_stats"] = stats
    # keep the runtime reference counter consistent with the seeded set
    ctx["payments_count"] = counter


def _payment_plan(rng, ctx, payees, templates, series_ids, fx_deals, bdays, today, now, full, acc_by_co, W) -> list[dict]:  # noqa: ANN001, C901
    plan: list[dict] = []
    nodes = [n for n in R.PAYMENT_TREE if not n.get("view_only")]
    node_w = {"ach_credit": 40, "ach_debit": 6, "wire_domestic": 18, "wire_intl": 10, "instant": 8, "book": 15, "check": 3, "card": 1}
    by_rail: dict[str, list[dict]] = {}
    for n in nodes:
        by_rail.setdefault(n["rail"], []).append(n)
    status_w = [("COMPLETED", 70), ("RETURNED", 2.5), ("REJECTED_BY_BANK", 3), ("REJECTED_BY_APPROVER", 2), ("CANCELLED", 3), ("FORMAT_REJECTED", 0.7), ("PENDING_APPROVAL", 2), ("PENDING_RELEASE", 0.8),
                ("SCHEDULED", 3), ("ON_HOLD", 1), ("EXPIRED", 0.6), ("RECALLED", 0.5), ("REVERSED", 0.4), ("DRAFT", 3), ("APPROVED", 0.3), ("DELETED", 0.4)]
    sts, ws = [x[0] for x in status_w], [x[1] for x in status_w]
    entry_modes = ["single", "single", "single", "template", "template_group", "batch", "import", "recurring", "api", "ai_draft"]
    for ckey, total in COMPANY_PAYMENTS.items():
        total = total if full else total // 8
        ops = [a for a in acc_by_co.get(ckey, []) if a["subtype"] in ("operating", "disbursement", "payroll", "commercial_checking", "small_business_checking") and a["currency"] == "USD" and a["status"] == "open"]
        if not ops:
            continue
        cid = W["companies"][ckey]
        creators = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("init") or login.startswith("treasurer") or login.startswith("owner"))]
        approvers = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("appr") or login.startswith("treasurer") or login == "cfo1" or login.startswith("owner"))]
        pl = payees[ckey]
        for i in range(total):
            rail = rng.choices(list(node_w), list(node_w.values()))[0]
            if ckey == "maple":
                rail = rng.choices(["ach_credit", "wire_domestic", "book", "check"], [60, 15, 15, 10])[0]
            elif ckey == "riverton":
                rail = rng.choices(["ach_credit", "wire_domestic", "book", "check", "ach_debit"], [60, 10, 12, 10, 8])[0]
            elif ckey == "harbor":
                rail = rng.choices(["ach_credit", "ach_debit", "wire_domestic", "book", "instant", "check"], [35, 20, 15, 15, 10, 5])[0]
            cand_nodes = by_rail[rail]
            if ckey == "riverton" and rail == "ach_credit":
                cand_nodes = [n for n in cand_nodes if n["payment_type"] in ("tax", "child_support", "payroll", "vendor", "corporate")]
                cand_nodes = [n for n in cand_nodes for _ in range(4 if n["payment_type"] in ("tax", "child_support") else 1)]
            if rail == "ach_credit" and ckey != "riverton":
                cand_nodes = [n for n in cand_nodes for _ in range({"corporate": 8, "payroll": 5, "vendor": 5, "tax": 2, "child_support": 1, "consumer": 2, "expense_reimbursement": 1, "international_ach": 1, "prenote": 1}.get(n["payment_type"], 1))]
            node = rng.choice(cand_nodes)
            plan.append(_one(rng, ckey, cid, node, ops, pl, creators, approvers, templates, series_ids, fx_deals, bdays, today, now, rng.choices(sts, ws)[0], rng.choice(entry_modes), ctx))
    # coverage: every tree node and every status at least 4 times across Northwind
    cov_nodes = nodes * 4
    for n in cov_nodes:
        ckey = "riverton" if n["payment_type"] in ("tax", "child_support") and rng.random() < 0.5 else "northwind"
        ops = [a for a in acc_by_co.get(ckey, []) if a["subtype"] in ("operating", "disbursement", "payroll") and a["currency"] == "USD" and a["status"] == "open"]
        if not ops:
            continue
        creators = [u for (ck, login), u in W["users"].items() if ck == ckey and login.startswith("init")]
        approvers = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("appr") or login.startswith("treasurer"))]
        plan.append(_one(rng, ckey, W["companies"][ckey], n, ops, payees[ckey], creators, approvers, templates, series_ids, fx_deals, bdays, today, now, "COMPLETED", rng.choice(entry_modes), ctx))
    for st in [x[0] for x in status_w]:
        for _ in range(6):
            ckey = "northwind"
            ops = [a for a in acc_by_co[ckey] if a["subtype"] in ("operating", "disbursement") and a["currency"] == "USD" and a["status"] == "open"]
            node = rng.choice(by_rail[rng.choice(["ach_credit", "wire_domestic", "wire_intl", "instant"])])
            creators = [u for (ck, login), u in W["users"].items() if ck == ckey and login.startswith("init")]
            approvers = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("appr") or login.startswith("treasurer"))]
            plan.append(_one(rng, ckey, W["companies"][ckey], node, ops, payees[ckey], creators, approvers, templates, series_ids, fx_deals, bdays, today, now, st, rng.choice(entry_modes), ctx))
    # transient statuses are pinned (the live pipeline would move them within seconds)
    for st in ("SCREENING", "VALIDATING", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED"):
        for _ in range(5):
            ckey = "northwind"
            ops = [a for a in acc_by_co[ckey] if a["subtype"] in ("operating", "disbursement") and a["currency"] == "USD" and a["status"] == "open"]
            node = rng.choice(by_rail[rng.choice(["ach_credit", "wire_domestic", "wire_intl"])])
            creators = [u for (ck, login), u in W["users"].items() if ck == ckey and login.startswith("init")]
            approvers = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("appr") or login.startswith("treasurer"))]
            spec = _one(rng, ckey, W["companies"][ckey], node, ops, payees[ckey], creators, approvers, templates, series_ids, fx_deals, bdays, today, now, st, "single", ctx)
            spec["created_at"] = now - timedelta(minutes=rng.randint(2, 40))
            spec["value_date"] = today
            spec["pinned"] = st in ("SCREENING", "VALIDATING", "AWAITING_TRANSMISSION")
            plan.append(spec)
    # payroll batches: group a few completed payroll runs
    for k in range(6):
        ckey = "northwind"
        ops = [a for a in acc_by_co[ckey] if a["subtype"] == "payroll" and a["currency"] == "USD" and a["status"] == "open"]
        if not ops:
            break
        d = bdays[(k + 1) * 14 % len(bdays)]
        node = next(n for n in nodes if n["payment_type"] == "payroll" and n["payment_subtype"] == "payroll_batch")
        creators = [u for (ck, login), u in W["users"].items() if ck == ckey and login.startswith("init")]
        approvers = [u for (ck, login), u in W["users"].items() if ck == ckey and (login.startswith("appr") or login.startswith("treasurer"))]
        cons = [p for p in payees[ckey] if p["type"] == "consumer"][:12]
        for p_ in cons:
            sp = _one(rng, ckey, W["companies"][ckey], node, ops[:1], [p_], creators[:1], approvers, templates, series_ids, fx_deals, bdays, today, now, "COMPLETED", "template_group", ctx)
            sp["value_date"], sp["created_at"] = d, datetime(d.year, d.month, d.day, 14, 0, tzinfo=timezone.utc) - timedelta(days=2)
            sp["batch_key"], sp["batch_name"] = f"payroll-{k}", f"Payroll run {d.isoformat()}"
            plan.append(sp)
    return plan


def _one(rng, ckey, cid, node, ops, payees, creators, approvers, templates, series_ids, fx_deals, bdays, today, now, status, entry_mode, ctx) -> dict:  # noqa: ANN001
    rail, ptype, sub = node["rail"], node["payment_type"], node["payment_subtype"]
    debit = rng.choice(ops)
    b2c = node.get("b2c", False)
    intl = rail == "wire_intl" or node.get("international")
    cands = [p for p in payees if (not intl and not p["intl"]) or (intl and p["intl"])]
    if rail == "ach_credit" or rail == "ach_debit":
        cands = [p for p in cands if (p["type"] == "consumer") == bool(b2c) and ("ach_credit" in p["rails"] or "ach_debit" in p["rails"])] or [p for p in payees if not p["intl"]]
    elif rail == "instant":
        cands = [p for p in cands if "instant" in p["rails"]] or [p for p in payees if not p["intl"]]
    if not cands:
        cands = payees
    py = rng.choice(cands)
    credit_account = None
    if rail == "book":
        others = [a for a in ctx["accounts"] if a["ckey"] == ckey and a["id"] != debit["id"] and a["currency"] == "USD" and a["status"] == "open" and a["category"] in ("demand_deposit", "structured", "savings_investment")]
        if ptype == "loan":
            loans = [a for a in ctx["accounts"] if a["ckey"].startswith(ckey) and a["category"] == "credit" and a["subtype"] in ("term_loan", "revolver")]
            credit_account = rng.choice(loans)["id"] if loans else None
            if sub == "drawdown" and credit_account:
                debit, credit_account = next(a for a in ctx["accounts"] if a["id"] == credit_account), debit["id"]
        elif ptype == "card":
            cards = [a for a in ctx["accounts"] if a["ckey"].startswith(ckey) and a["subtype"] == "commercial_card"]
            credit_account = rng.choice(cards)["id"] if cards else (rng.choice(others)["id"] if others else None)
        else:
            credit_account = rng.choice(others)["id"] if others else None
        if credit_account is None:
            rail, ptype, sub = "ach_credit", "corporate", "ccd"
    size = {"wire_domestic": 60000, "wire_intl": 90000, "instant": 6000, "ach_credit": 9000, "ach_debit": 4000, "book": 40000, "check": 3000, "card": 1500}.get(rail, 5000)
    if ptype == "payroll":
        size = 2800
    if ptype == "tax":
        size = 45000
    if ptype == "child_support":
        size = 420
    if ckey == "maple":
        size = 700
    amount = Decimal(str(round(rng.lognormvariate(0, 0.9) * size, 2)))
    cents = rng.random()
    if rail == "instant":
        amount = min(amount, Decimal("95000"))
    if not node.get("prenote"):
        amount = max(amount, Decimal("25.00"))
    else:
        amount = Decimal("0")
    if rail == "wire_intl" and rng.random() < 0.6:
        pass
    # magic demo amounts on non-completed outcomes
    if status == "REJECTED_BY_BANK":
        amount = Decimal(int(amount)) + Decimal(rng.choice(["0.13", "0.14"]))
    elif status == "FORMAT_REJECTED":
        amount = Decimal(int(amount)) + Decimal("0.99")
    elif status == "ON_HOLD" and rng.random() < 0.3:
        amount = Decimal(int(amount)) + Decimal("0.66")
    elif cents < 0.04 and status == "COMPLETED":
        amount = Decimal(int(amount)) + Decimal(rng.choice(["0.13", "0.14", "0.99", "0.66"])) if False else amount
    # dates
    future = status in ("SCHEDULED",)
    recent = status in ("PENDING_APPROVAL", "PENDING_RELEASE", "ON_HOLD", "FORMAT_REJECTED", "DRAFT", "APPROVED", "EXPIRED", "REJECTED_BY_APPROVER", "CANCELLED") and rng.random() < 0.85
    if future:
        vd = today + timedelta(days=rng.randint(1, 20))
        created = now - timedelta(hours=rng.randint(2, 70))
    elif recent:
        vd = bdays[rng.randint(0, 3)] if status not in ("DRAFT",) else today + timedelta(days=rng.randint(0, 5))
        created = now - timedelta(hours=rng.randint(1, 60))
    else:
        vd = bdays[min(len(bdays) - 1, int(len(bdays) * (1 - rng.random() ** 1.4)))]
        created = datetime(vd.year, vd.month, vd.day, rng.randint(9, 15), rng.randint(0, 59), tzinfo=timezone.utc) - timedelta(days=rng.randint(0, 2))
    return {"ckey": ckey, "company_id": cid, "node": node, "rail": rail, "ptype": ptype, "sub": sub, "debit": debit, "payee": py, "credit_account": credit_account, "amount": amount, "status": status, "value_date": vd,
            "created_at": created, "creator": rng.choice(creators), "approver": rng.choice(approvers) if approvers else None, "entry_mode": entry_mode,
            "template": rng.choice(templates.get(ckey, [None])) if entry_mode in ("template", "template_group") and templates.get(ckey) else None,
            "series": rng.choice(series_ids[ckey]) if entry_mode == "recurring" and series_ids.get(ckey) else None, "fx_deal": rng.choice(fx_deals[ckey]) if ckey in fx_deals and rail == "wire_intl" and rng.random() < 0.15 else None,
            "same_day": rail == "ach_credit" and rng.random() < 0.12, "ctx": ctx}


def _build_payment(s: Session, spec: dict, ref: str, rng: random.Random, W: dict, now: datetime) -> Payment:  # noqa: C901
    node, py, status = spec["node"], spec["payee"], spec["status"]
    rail, ptype, sub = spec["rail"], spec["ptype"], spec["sub"]
    ccy = "USD"
    amount = spec["amount"]
    pay_ccy_for_intl = None
    if rail == "wire_intl":
        pay_ccy_for_intl = py["ccy"] if py["ccy"] != "USD" and rng.random() < 0.7 else "USD"
        ccy = pay_ccy_for_intl
        if ccy != "USD":
            amount = (amount * Decimal(str(round(1 / rates.mid.get(ccy, 1), 4)))).quantize(Decimal("0.01"))
            if status == "COMPLETED":
                pass
    if node.get("prenote"):
        amount = Decimal("0")
    base = rates.convert(amount, ccy, "USD")
    debit_amount = base if ccy != "USD" else amount
    fx_rate = (amount / base).quantize(Decimal("0.00000001")) if ccy != "USD" and base else None
    vd = spec["value_date"]
    ca = spec["created_at"]
    sep = rng.random() < 0.2 and spec["ckey"] == "northwind"
    chain = chain_for(status, rail, sep and status not in ("PENDING_APPROVAL", "REJECTED_BY_APPROVER", "DRAFT", "CANCELLED", "EXPIRED"))
    snapshot = {"name": py["name"], "type": py["type"], "address": {"line1": "1 Demo Street", "city": "Boston"}, "country": py["country"], "email": f"ap@{py['name'].split()[0].lower()}.example",
                "account_number_enc": security.encrypt(py["acct"]["account_number"]), "last4": py["acct"]["account_number"][-4:], "routing_number": py["acct"].get("routing_number"), "bic": py["acct"].get("bic"),
                "iban": py["acct"].get("iban"), "local_clearing_code": py["acct"].get("local_clearing_code"), "bank_name": py["acct"].get("bank_name"), "bank_country": py["acct"].get("bank_country", "US"),
                "intermediary_bic": None, "account_type": "checking"}
    uetr = str(uuid.uuid4()) if rail == "wire_intl" else None
    sec = node.get("sec")
    p = Payment(id=uuid7(), company_id=spec["company_id"], reference=ref, customer_reference=f"REF{rng.randint(10**5, 10**6)}" if rng.random() < 0.6 else None, rail=rail, payment_type=ptype, payment_subtype=sub,
                entry_mode=spec["entry_mode"], sec_code=sec, same_day_ach=spec["same_day"], addenda_type=node.get("addenda"), is_prenote=bool(node.get("prenote")), debit_account_id=spec["debit"]["id"],
                credit_account_id=spec["credit_account"], payee_id=py["id"] if rail not in ("book", "card") or ptype == "book_transfer" else None, payee_account_id=py["acct_id"] if rail not in ("book", "card") else None,
                one_time_payee_json=snapshot if rail not in ("book", "card") else None, payee_name=py["name"] if rail not in ("book", "card") else (rng.choice(["Operating", "Payroll", "Reserve", "Term Loan A"])),
                amount=amount, currency=ccy, debit_amount=debit_amount, debit_currency="USD", base_amount=base, fx_rate=fx_rate, fx_deal_id=spec.get("fx_deal") if ccy != "USD" else None,
                value_date=vd.isoformat(), effective_date=vd.isoformat(), settlement_date=vd.isoformat() if rail.startswith("ach") else None, purpose_code="GDDS" if rail == "wire_intl" else None,
                remittance_text=rng.choice(names.MEMOS) + f" {rng.randint(1000, 9999)}", charges=rng.choice(["SHA", "OUR", "BEN"]) if rail == "wire_intl" else None, status=status, direction="OUT",
                template_id=spec["template"].id if spec.get("template") else None, recurring_series_id=spec.get("series"), country=py["country"] if rail not in ("book", "card") else "US",
                international=rail == "wire_intl" or bool(node.get("international")), is_b2c=bool(node.get("b2c")), dc="D" if rail == "ach_debit" else "C", created_by=spec["creator"],
                submitted_at=ca + timedelta(minutes=5) if status != "DRAFT" else None, e2e_id=ref, created_at=ca, updated_at=ca, uetr=uetr)
    # references per rail
    seq = rng.randint(1, 9_999_999)
    if rail in ("ach_credit", "ach_debit") and status not in ("DRAFT", "PENDING_APPROVAL", "REJECTED_BY_APPROVER", "CANCELLED", "EXPIRED", "SCHEDULED", "DELETED"):
        p.trace_number = f"02100002{seq:07d}"
        p.ach_batch_number = f"{rng.randint(1, 999):03d}"
        p.ach_entry_desc = {"payroll": "PAYROLL", "tax": "TAX PYMT", "child_support": "CHILD SUPP", "vendor": "VENDOR"}.get(ptype, "PAYMENT")
    if rail == "wire_domestic" and status in ("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED", "RETURNED", "RECALLED", "REJECTED_BY_BANK"):
        p.imad = f"{vd:%Y%m%d}MMQFMP{seq % 10**6:06d}"
        p.omad = f"{vd:%Y%m%d}B1QDRC{(seq * 7) % 10**6:06d}"
    if rail in ("wire_domestic", "wire_intl", "instant"):
        p.iso_message_id = f"MSG{ref}"
    fee = Decimal({"wire_domestic": "15.00", "wire_intl": "35.00", "instant": "0.45", "ach_credit": "0.25", "ach_debit": "0.30", "check": "1.50", "book": "0.00", "card": "0.00"}[rail])
    p.fee_amount, p.fees_json = fee, {"amount": str(fee), "currency": "USD"}
    # risk
    if rng.random() < 0.08 or status == "ON_HOLD":
        score = rng.randint(380, 880) if status == "ON_HOLD" else rng.randint(40, 520)
        band = next(b[0] for b in R.RISK_BANDS if b[1] <= score <= b[2])
        p.risk_score, p.risk_band = score, band
        p.risk_factors_json = [{"rule": "new_payee_large", "points": 260, "reason": "New payee with a large amount.", "client_visible": True}] if score > 400 else [{"rule": "after_hours", "points": 120, "reason": "Initiated outside normal hours.", "client_visible": True}]
    # status specifics
    if status == "ON_HOLD":
        p.hold_type = rng.choice(["fraud", "sanctions", "funds", "callback", "cool_off"])
        p.status_reason = {"fraud": "Held for a security review.", "sanctions": "Held for a compliance review (potential sanctions match). No action is needed from you.", "funds": "Held for funds: the debit account balance is too low.",
                           "callback": "Held for call-back confirmation of a large international wire.", "cool_off": "Held: bank details for this payee changed recently."}[p.hold_type]
        if p.hold_type == "sanctions":
            p.amount = Decimal(int(p.amount)) + Decimal("0.66")
    elif status == "FORMAT_REJECTED":
        field = {"wire_intl": ("Creditor agent BIC", "Creditor agent BIC must be 8 or 11 characters; you entered 9."), "instant": ("Creditor agent BIC", "Creditor agent BIC must be 8 or 11 characters; you entered 9.")}.get(
            rail, ("RDFI routing number", "Routing number fails the check-digit test. Check the 9-digit ABA number with the payee's bank."))
        p.format_error_json = {"errors": [{"field": field[0], "message": field[1], "code": "FORMAT"}], "kind": "pacs.008" if rail != "ach_credit" else "nacha"}
        p.status_reason = f"{field[0]}: {field[1]}"
    elif status == "REJECTED_BY_BANK":
        p.reject_code = "AC01" if int(p.amount * 100) % 100 == 13 else "AM04"
        p.status_reason = f"Rejected by the payment hub: {p.reject_code} - {ref_data.ISO_REASONS[p.reject_code]}"
    elif status == "RETURNED":
        p.return_code = rng.choice(["R01", "R02", "R03", "R04", "R16"] if rail == "ach_credit" else ["R10", "R29", "R07"]) if rail.startswith("ach") else None
        p.status_reason = f"Returned by the receiving bank: {p.return_code or 'wire return'}"
        p.returned_at = ca + timedelta(days=3)
        if rail not in ("ach_credit", "ach_debit"):
            p.return_code = None
    elif status == "COMPLETED" and rail.startswith("ach") and rng.random() < 0.025:
        p.noc_code = rng.choice(["C01", "C02", "C03"])
    elif status == "REJECTED_BY_APPROVER":
        p.status_reason = rng.choice(["Amount does not match the invoice.", "Wrong payee, please recreate.", "Not approved by budget owner."])
    elif status == "EXPIRED":
        p.status_reason = "Not fully approved before the cut-off on the value date. Re-date it to send."
    elif status == "SCHEDULED":
        p.status_reason = f"Scheduled for {vd.isoformat()}"
    if rail == "wire_domestic" and status == "RECALLED":
        p.behaviour_json = {"recall": {"status": "accepted", "reason": "Duplicate payment", "requested_at": (ca + timedelta(hours=3)).isoformat(), "due": (ca + timedelta(hours=3)).isoformat()}}
    if status == "SCHEDULED" or status in ("ON_HOLD", "PENDING_RELEASE", "PENDING_APPROVAL"):
        p.behaviour_json = {**(p.behaviour_json or {}), "limits_consumed": False}
    if status in ("SCREENING", "VALIDATING", "AWAITING_TRANSMISSION") or spec.get("pinned"):
        p.behaviour_json = {**(p.behaviour_json or {}), "seed_pinned": True}
    if status in ("TRANSMITTED", "ACKNOWLEDGED") and rail in ("wire_domestic", "wire_intl", "ach_credit"):
        due = now + timedelta(seconds=rng.randint(20, 240))
        p.behaviour_json = {**(p.behaviour_json or {}), "hub": {"plan": {"outcome": "ok"}, "ack_at": (now + timedelta(seconds=rng.randint(5, 40))).isoformat(), "complete_at": due.isoformat(), "acked": status == "ACKNOWLEDGED"}}
    # timeline
    t = ca
    prev = None
    for i, st in enumerate(chain):
        t = t + timedelta(minutes=rng.randint(1, 90) if st in ("APPROVED", "PENDING_RELEASE") else (rng.randint(0, 4) if st != "COMPLETED" else rng.randint(2, 180)))
        actor = {"DRAFT": "creator", "PENDING_APPROVAL": "creator", "APPROVED": "approver", "PENDING_RELEASE": "system", "CANCELLED": "creator", "REJECTED_BY_APPROVER": "approver"}.get(st, "system")
        name = ("Seed user" if actor in ("creator", "approver") else "system")
        s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=min(t, now), from_status=prev, to_status=st, actor=name, reason=(p.status_reason if st == status else REASONS.get(st)), payload_json={}))
        prev = st
        if st == "APPROVED":
            p.approved_at, p.approved_by = min(t, now), spec["approver"]
        if st == "TRANSMITTED":
            p.transmitted_at = min(t, now)
        if st == "COMPLETED":
            p.completed_at = min(t, now)
    p.updated_at = min(t, now)
    if status in ("COMPLETED", "RETURNED", "REVERSED", "TRANSMITTED", "ACKNOWLEDGED", "RECALLED", "SCHEDULED", "APPROVED", "PENDING_RELEASE"):
        p.approvals_required = 1
        p.approvals_done = 1
    s.add(p)
    # addenda
    if node.get("addenda") == "TXP":
        s.add(PaymentAddenda(payment_id=p.id, type="TXP", fields_json={"taxpayer_id": "123456789", "tax_type_code": "94105", "period_end": (vd.replace(day=1) - timedelta(days=1)).isoformat(),
                                                                      "amounts": [{"type": "1", "amount": str(p.amount)}]}))
    elif node.get("addenda") == "DED":
        s.add(PaymentAddenda(payment_id=p.id, type="DED", fields_json={"case_id": f"CASE{rng.randint(10**6, 10**7)}", "employee_name": py["name"], "ssn": "XXXXX1234", "pay_date": vd.isoformat(), "fips_code": "36061", "medical_support": rng.random() < 0.3,
                                                                      "termination": False}))
    elif node.get("addenda") == "EDI820":
        s.add(PaymentAddenda(payment_id=p.id, type="CTX", fields_json={"invoices": [{"invoice": f"INV-{rng.randint(1000, 9999)}", "amount": str(p.amount)}]}))
    # ledger transactions (consumed by the history seeder so balances stay consistent)
    ctx = spec["ctx"]
    kw = dict(related_payment_id=p.id, originated_in_portal=1, initiated_by=p.created_by, origination_channel={"single": "portal", "template": "template", "template_group": "template", "batch": "portal", "import": "import",
                                                                                                                  "recurring": "recurring", "api": "api", "ai_draft": "portal"}[spec["entry_mode"]],
              counterparty_name=p.payee_name, customer_ref=p.customer_reference or ref, end_to_end_id=ref, remittance_text=p.remittance_text, trace_number=p.trace_number, uetr=p.uetr, imad=p.imad, omad=p.omad)
    if status in ("COMPLETED", "RETURNED", "REVERSED") or (status in ("TRANSMITTED", "ACKNOWLEDGED") and rail != "ach_credit"):
        d = vd if status != "TRANSMITTED" else None
        d = d or (now.date())
        if rail == "book":
            ctx["payment_txns"].append({"acct": spec["debit"], "date": d, "dc": "D", "cents": int(p.amount * 100), "bai": "501" if ptype != "loan" else "555", "rail": "internal" if ptype == "internal_transfer" else ("loan" if ptype == "loan" else "book"),
                                        "desc": f"TRANSFER {ref}", "kw": kw})
            ca_ = next((a for a in ctx["accounts"] if a["id"] == spec["credit_account"]), None)
            if ca_:
                ctx["payment_txns"].append({"acct": ca_, "date": d, "dc": "C", "cents": int(p.amount * 100), "bai": "201" if ptype != "loan" else "561", "rail": "internal" if ptype == "internal_transfer" else ("loan" if ptype == "loan" else "book"),
                                            "desc": f"TRANSFER {ref} FROM {spec['debit'].get('nick', '')}", "kw": kw})
        elif rail in ("ach_credit", "wire_domestic", "wire_intl", "instant"):
            bai = {"ach_credit": "469", "wire_domestic": "495", "wire_intl": "491", "instant": "495"}[rail]
            rr = {"ach_credit": "ach", "wire_domestic": "wire", "wire_intl": "intl_wire", "instant": "rtp"}[rail]
            ctx["payment_txns"].append({"acct": spec["debit"], "date": d, "dc": "D", "cents": int(debit_amount * 100), "bai": bai, "rail": rr, "desc": f"{rr.upper()} {p.payee_name}", "kw": {**kw, "sec_code": (sec or "").replace("+", "") or None, "rail_subtype": sec or sub,
                                         "addenda_type": node.get("addenda")}})
            if fee > 0:
                ctx["payment_txns"].append({"acct": spec["debit"], "date": d, "dc": "D", "cents": int(fee * 100), "bai": "672" if rail.startswith("wire") else "673", "rail": "fee", "desc": f"FEE {ref}", "kw": {"related_payment_id": p.id, "category": "Bank fee"}})
            if status == "RETURNED":
                ctx["payment_txns"].append({"acct": spec["debit"], "date": min(now.date(), d + timedelta(days=3)), "dc": "C", "cents": int(debit_amount * 100), "bai": "146", "rail": "return", "desc": f"ACH RETURN {p.return_code}",
                                            "kw": {"related_payment_id": p.id, "rail_subtype": p.return_code, "counterparty_name": p.payee_name}})
        elif rail == "ach_debit":
            ctx["payment_txns"].append({"acct": spec["debit"], "date": d, "dc": "C", "cents": int(p.amount * 100), "bai": "142", "rail": "ach", "desc": f"ACH COLLECTION {p.payee_name}", "kw": {**kw, "sec_code": (sec or "CCD").replace("+", "")}})
    return p


def _sample_files(s: Session, ctx: dict, payees: dict, aba_dir: list[str], W: dict, rng: random.Random, today: date) -> None:
    """Sample import files in /seed/files (valid and invalid NACHA, pain.001, CSV) and two FileImport history rows."""
    SEED_FILES.mkdir(parents=True, exist_ok=True)
    nw = payees["northwind"]
    consumers = [p for p in nw if p["type"] == "consumer" and p["acct"].get("routing_number")][:6]
    biz = [p for p in nw if p["type"] == "business" and p["acct"].get("routing_number") and not p["intl"]][:6]
    eff = today + timedelta(days=2)
    while eff.weekday() >= 5:
        eff += timedelta(days=1)

    def entries(ps, tc, scale):  # noqa: ANN001, ANN202
        return [nacha.AchEntry(tc, p["acct"]["routing_number"], p["acct"]["account_number"], int(rng.uniform(40000, 250000) * scale), f"ID{i:04d}", p["name"][:22]) for i, p in enumerate(ps, start=1)]

    ppd = nacha.AchBatch("NORTHWIND PAYRL", "1550000001", "PPD", "PAYROLL", eff, "02100002", 1, entries=entries(consumers, "22", 0.01))
    ccd = nacha.AchBatch("NORTHWIND AP", "1550000001", "CCD", "VENDOR", eff, "02100002", 2, entries=entries(biz, "22", 0.05))
    text = nacha.build_file([ppd, ccd], "021000021", "1550000001", "DEMO BANK", "NORTHWIND HOLDINGS")
    (SEED_FILES / "valid_ach_payroll_and_vendors.ach").write_text(text, encoding="ascii")
    lines = text.splitlines()
    bad = list(lines)
    first6 = next(i for i, l in enumerate(bad) if l.startswith("6"))
    r = bad[first6]
    bad[first6] = r[:3] + r[3:11] + str((int(r[11]) + 3) % 10) + r[12:]  # break a routing check digit
    second6 = next(i for i, l in enumerate(bad) if l.startswith("6") and i > first6)
    bad[second6] = bad[second6][:29] + "0000000000" + bad[second6][39:]  # zero amount
    bad[-5] = bad[-5][:50] + "0" * 10 + bad[-5][60:] if len(bad) > 6 else bad[-5]
    (SEED_FILES / "invalid_ach_bad_routing_and_totals.ach").write_text("\n".join(bad) + "\n", encoding="ascii")
    # pain.001 valid + invalid (BIC with 9 characters)
    intl = [p for p in nw if p["intl"] and p["acct"].get("bic")][:4]
    xs = []
    for i, p in enumerate(intl):
        xs.append(iso.CreditTransfer(f"E2E-IMP-{i + 1}", Decimal(rng.randint(5000, 60000)), "USD", iso.Party(p["name"], [], "London", p["country"]), iso.Acct(iban=p["acct"].get("iban"), other=p["acct"]["account_number"]),
                                     iso.Agent(bic=p["acct"]["bic"]), remittance=[f"Invoice {rng.randint(1000, 9999)}"], uetr=str(uuid.uuid4()), purpose="GDDS"))
    ins = iso.PaymentInstruction("PMTINF-1", eff, iso.Party("Northwind Holdings Inc"), iso.Acct(other="1234567890", currency="USD"), iso.Agent(aba="021000021"), xs, "SHA")
    (SEED_FILES / "valid_pain001_international.xml").write_bytes(iso.build_pain001("IMPORT-0001", "Northwind Holdings", [ins]))
    xs[0].creditor_agent = iso.Agent(bic=xs[0].creditor_agent.bic + "X")  # 9 characters
    (SEED_FILES / "invalid_pain001_bad_bic.xml").write_bytes(iso.build_pain001("IMPORT-0002", "Northwind Holdings", [iso.PaymentInstruction("PMTINF-1", eff, iso.Party("Northwind Holdings Inc"), iso.Acct(other="1234567890"),
                                                                                                                                              iso.Agent(aba="021000021"), xs, "SHA")]))
    # CSVs
    hdr = "name,amount,currency,account_number,routing_number,bank_name,remittance,type\n"
    good = "".join(f"{p['name']},{rng.randint(500, 9000)}.00,USD,{p['acct']['account_number']},{p['acct']['routing_number']},{p['acct'].get('bank_name') or ''},Invoice {rng.randint(1000, 9999)},{p['type']}\n" for p in biz)
    (SEED_FILES / "payments_valid.csv").write_text(hdr + good, encoding="utf-8")
    bad_csv = good + "Bad Amount LLC,12x.00,USD,123456789,021000021,Demo,test,business\nMissing Routing Inc,500.00,USD,99887766,,Some Bank,test,business\nBad Check Digit Co,700.00,USD,5544332211,021000022,Some Bank,test,business\n,300.00,USD,111,021000021,,no name,business\n"
    (SEED_FILES / "payments_with_errors.csv").write_text(hdr + bad_csv, encoding="utf-8")
    (SEED_FILES / "README.txt").write_text("Sample payment files for the import screens (Payments > Import).\nvalid_* files import cleanly; invalid_* / *_with_errors files show row-level errors with fix hints.\n", encoding="utf-8")
    s.add(FileImport(id=uuid7(), company_id=W["companies"]["northwind"], kind="payments", format="nacha", filename="valid_ach_payroll_and_vendors.ach", status="submitted", rows_total=12, rows_ok=12, rows_error=0,
                     errors_json=[], rows_json=[], progress=100, created_by=W["users"][("northwind", "init1")]))
    s.add(FileImport(id=uuid7(), company_id=W["companies"]["northwind"], kind="payments", format="csv", filename="payments_with_errors.csv", status="partially_rejected", rows_total=10, rows_ok=6, rows_error=4,
                     errors_json=[], rows_json=[], progress=100, created_by=W["users"][("northwind", "init1")]))


_ = (Alert, ApprovalAction, Company, LegalEntity, User, Account)
