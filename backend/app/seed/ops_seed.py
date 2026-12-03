"""Seed operations data (SPEC 11): positive pay, stop payments, ACH filters. Later phases add fraud, liquidity, receivables, loans and cards here."""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone

from app.core import registries as R
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.simulators import names

BIG = 10_000


def seed_ops(s: Session, rng: random.Random, ctx: dict) -> None:
    ctx["ops_stats"] = {}
    for fn in ("_pospay", "_fraud", "_liquidity", "_receivables", "_credit", "_cards"):
        f = globals().get(fn)
        if f:
            f(s, rng, ctx)


def _cutoff_for_demo(now_local: datetime) -> datetime:
    """Seeded open exceptions get a decision cut-off that is still in the future so the demo works at any time of day."""
    eleven = now_local.replace(hour=11, minute=0, second=0, microsecond=0)
    return eleven if eleven > now_local + timedelta(minutes=30) else now_local + timedelta(hours=4)


def _pospay(s: Session, rng: random.Random, ctx: dict) -> None:  # noqa: C901
    accounts, W = ctx["accounts"], ctx["W"]
    today = clock.today()
    now_local = clock.bank_now()
    pp = [a for a in accounts if ("positive_pay" in a["services"] or "reverse_positive_pay" in a["services"]) and a["status"] == "open"]
    ppids = {a["id"]: a for a in pp}
    conn = s.connection().connection
    cur = conn.cursor()
    iso_now = utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    # issues derived from paid checks of the last 90 days
    since = (today - timedelta(days=90)).isoformat()
    rows = cur.execute("""SELECT account_id, company_id, check_number, amount, counterparty_name, COALESCE(check_issue_date, posted_date), posted_date FROM "transaction"
                          WHERE rail = 'check_paid' AND check_number IS NOT NULL AND status IN ('posted','returned') AND posted_date >= ?""", (since,)).fetchall()
    seen: set[tuple] = set()
    issue_rows: list[tuple] = []
    max_no: dict[str, int] = {}
    for aid, cid, num, amt, payee, idate, pdate in rows:
        if aid not in ppids or (aid, num) in seen or not str(num).isdigit():
            continue
        seen.add((aid, num))
        max_no[aid] = max(max_no.get(aid, 0), int(num))
        issue_rows.append((uuid7(), iso_now, iso_now, 1, cid, aid, num, amt, idate, payee, 0, 0, "paid", pdate, "file" if rng.random() < 0.5 else "portal", None))
    stale_days = 180
    n_out = 0
    for a in pp:
        base = max_no.get(a["id"], rng.randint(20000, 60000))
        for k in range(rng.randint(4, 22) if a["subtype"] != "positive_pay_only" else 6):
            num = str(base + 100 + k)
            if (a["id"], num) in seen:
                continue
            seen.add((a["id"], num))
            d = today - timedelta(days=rng.randint(1, 40))
            amt = rng.randint(250, 90000) * BIG + rng.randint(0, 99) * 100
            void = rng.random() < 0.03
            issue_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], num, amt, d.isoformat(), rng.choice(names.VENDORS), int(void), 0, "void" if void else "outstanding", None,
                               rng.choice(["manual", "file", "portal"]), None))
            n_out += 1
        if rng.random() < 0.35:  # a couple of stale issues
            num = str(base - 500 - rng.randint(1, 50))
            if (a["id"], num) not in seen:
                seen.add((a["id"], num))
                d = today - timedelta(days=stale_days + rng.randint(15, 120))
                issue_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], num, rng.randint(300, 20000) * BIG, d.isoformat(), rng.choice(names.VENDORS), 0, 1, "stale", None, "file", None))
    cur.executemany("""INSERT INTO check_issue (id, created_at, updated_at, version, company_id, account_id, check_number, amount, issue_date, payee_name, void, stale, status, paid_date, source, payment_id)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [r[:3] + (1,) + r[4:] if False else r for r in issue_rows])
    # open exceptions due today (decision cut-off still ahead) + decided history
    cutoff = _cutoff_for_demo(now_local).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    quotas = {"northwind": 25, "greenfield": 4, "harbor": 3, "riverton": 3, "maple": 0}
    kinds = ["AMOUNT_MISMATCH", "PAYEE_MISMATCH", "NO_ISSUE", "DUPLICATE", "STALE", "VOID"]
    pres_rows, exc_rows = [], []
    ctx["open_exceptions"] = 0
    for ckey, quota in quotas.items():
        co_pp = [a for a in pp if a["ckey"].startswith(ckey) and a["subtype"] in ("operating", "disbursement", "cda", "positive_pay_only", "payroll", "commercial_checking")]
        if not co_pp:
            continue
        for i in range(quota):
            a = rng.choice(co_pp)
            reason = kinds[i % len(kinds)]
            num = str(rng.randint(70000, 99999))
            amt = rng.randint(400, 120000) * BIG + rng.randint(0, 99) * 100
            issued = amt - rng.randint(500, 9000) * BIG if reason == "AMOUNT_MISMATCH" else (amt if reason != "NO_ISSUE" else None)
            pid = uuid7()
            payee = rng.choice(names.VENDORS) + (" Holdings" if reason == "PAYEE_MISMATCH" else "")
            pres_rows.append((pid, iso_now, iso_now, 1, a["company_id"], a["id"], num, amt, today.isoformat(), 1 if i % 2 else 2, payee, f"chk-{num}", f"chkb-{num}", "clearing", "exception", None))
            exc_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], "check", pid, None, num, amt, issued, payee, rng.choice(names.VENDORS) if reason == "PAYEE_MISMATCH" else payee, None, None, None,
                             f'["{reason}"]', "open", None, None, cutoff, None, today.isoformat(), f"chk-{num}", f"chkb-{num}", 0))
        reverse = [a for a in pp if a["ckey"].startswith(ckey) and "reverse_positive_pay" in a["services"]]
        for a in reverse[:3]:  # reverse positive pay: every presented item is listed for review
            for j in range(rng.randint(2, 4)):
                num = str(rng.randint(20000, 40000))
                amt = rng.randint(300, 40000) * BIG
                pid = uuid7()
                pres_rows.append((pid, iso_now, iso_now, 1, a["company_id"], a["id"], num, amt, today.isoformat(), 1, rng.choice(names.VENDORS), f"chk-{num}", f"chkb-{num}", "clearing", "exception", None))
                exc_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], "check", pid, None, num, amt, None, None, None, None, None, None, '["REVERSE_REVIEW"]', "open", None, None, cutoff, None,
                                 today.isoformat(), f"chk-{num}", f"chkb-{num}", 0))
    # ACH exceptions (unauthorised originators)
    for ckey, n in (("northwind", 6), ("greenfield", 2)):
        co = [a for a in pp if a["ckey"].startswith(ckey) and "ach_filter" in a["services"]] or [a for a in accounts if a["ckey"].startswith(ckey) and "ach_filter" in a["services"]]
        for i in range(n if co else 0):
            a = rng.choice(co)
            o = names.ORIGINATORS[-1 - (i % 2)]
            exc_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], "ach", None, f"ACH{rng.randint(10**7, 10**8)}", None, rng.randint(900, 48000) * BIG, None, None, None, o[0], o[1],
                             "CCD", '["UNAUTHORISED_ORIGINATOR"]', "open", None, None, cutoff, None, today.isoformat(), None, None, 0))
    ctx["open_exceptions"] = sum(1 for r in exc_rows if r[18] == "open")
    # decided history for the reports
    users = {ck: [u for (c2, login), u in W["users"].items() if c2 == ck and login.startswith(("pospay", "treasurer", "owner"))] for ck in W["companies"]}
    for _ in range(160 if ctx["scale"] >= 1 else 30):
        a = rng.choice(pp)
        d = today - timedelta(days=rng.randint(1, 60))
        if d.weekday() >= 5:
            continue
        reason = rng.choice(kinds)
        num = str(rng.randint(10000, 99999))
        amt = rng.randint(300, 80000) * BIG
        status = rng.choices(["paid", "returned", "defaulted"], [50, 38, 12])[0]
        decider = rng.choice(users.get(a["ckey"], [None]) or [None]) if status != "defaulted" else None
        decided_at = f"{d.isoformat()}T{rng.randint(13, 15)}:{rng.randint(0, 59):02d}:00.000Z"
        exc_rows.append((uuid7(), iso_now, iso_now, 1, a["company_id"], a["id"], "check", None, None, num, amt, amt, rng.choice(names.VENDORS), None, None, None, None, f'["{reason}"]', status, decider,
                         decided_at, f"{d.isoformat()}T15:00:00.000Z", "Amount does not match" if status != "paid" else None, d.isoformat(), f"chk-{num}", f"chkb-{num}", 0))
    cur.executemany("""INSERT INTO presented_item (id, created_at, updated_at, version, company_id, account_id, check_number, amount, presented_date, presentment, payee_name_ocr, image_front_key, image_back_key,
                       channel, match_status, check_issue_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", pres_rows)
    cur.executemany("""INSERT INTO pp_exception (id, created_at, updated_at, version, company_id, account_id, kind, presented_item_id, ach_entry_ref, check_number, amount, issued_amount, payee_name,
                       issued_payee_name, originator_name, originator_company_id, sec_code, reason_codes, status, decision_by, decision_at, decision_cutoff_at, return_reason, exception_date,
                       image_front_key, image_back_key, pending_approval) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11], r[12], r[13], r[14], r[15], r[16], r[17], r[18], r[19], r[20], r[21], r[22], r[23], r[24], r[25], r[26]) for r in exc_rows])
    # ---- stop payments
    from app.models.ops import StopPayment

    for ckey, n in (("northwind", 14), ("greenfield", 3), ("riverton", 2), ("maple", 1), ("harbor", 2)):
        co = [a for a in accounts if a["ckey"].startswith(ckey) and a["category"] in ("demand_deposit", "structured") and a["status"] == "open" and not a["external"]]
        for i in range(n if co else 0):
            a = rng.choice(co)
            st = rng.choices(["active", "active", "active", "expired", "cancelled"], k=1)[0]
            first = rng.randint(30000, 60000)
            rngd = i % 3 == 0
            dur = rng.choice([6, 12])
            created = today - timedelta(days=rng.randint(5, 200))
            s.add(StopPayment(id=uuid7(), company_id=a["company_id"], account_id=a["id"], check_from=str(first), check_to=str(first + rng.randint(3, 20)) if rngd else None,
                              amount=None if rngd else Decimal(rng.randint(200, 9000)), reason=rng.choice(["Lost", "Stolen", "Duplicate", "Dispute with vendor", "Issued in error"]), duration_months=dur,
                              auto_renew=i % 4 == 0, expires_at=(created + timedelta(days=30 * dur)).isoformat() if st != "active" else (today + timedelta(days=rng.randint(10, 300))).isoformat(),
                              status=st, fee=Decimal("25"), created_by=W["users"].get((a["ckey"], "treasurer1")) or W["users"].get((a["ckey"], "owner1"))))
    # ---- ACH filter rules (authorised originators, block all, credit block)
    from app.models.ops import AchFilterRule

    afa = [a for a in accounts if "ach_filter" in a["services"] and a["status"] == "open"]
    for i, a in enumerate(afa):
        mode = "allow_listed" if i % 6 else "block_all"
        if mode == "block_all":
            s.add(AchFilterRule(id=uuid7(), company_id=a["company_id"], account_id=a["id"], mode="block_all", direction="debit"))
            continue
        for o in rng.sample(names.ORIGINATORS[:8], k=rng.randint(1, 3)):
            s.add(AchFilterRule(id=uuid7(), company_id=a["company_id"], account_id=a["id"], mode="allow_listed", direction="debit", originator_company_id=o[1], originator_name=o[0],
                                max_amount=Decimal(rng.choice([5000, 25000, 100000])), sec_codes=rng.choice([["CCD"], ["CCD", "CTX"], ["PPD", "CCD"]]), expires_at=(today + timedelta(days=rng.randint(60, 700))).isoformat()
                                if i % 5 else (today - timedelta(days=10)).isoformat()))
        if i % 9 == 0:
            s.add(AchFilterRule(id=uuid7(), company_id=a["company_id"], account_id=a["id"], mode="block_all", direction="credit"))
    s.flush()
    ctx["ops_stats"]["pospay"] = {"issues": len(issue_rows), "exceptions": len(exc_rows), "open": ctx["open_exceptions"]}
    _ = (date, time, text)


def _fraud(s: Session, rng: random.Random, ctx: dict) -> None:  # noqa: C901
    """Fraud models, cases for held payments, sanctions hits, historical cases (SPEC 11)."""
    from sqlalchemy import select

    from app.domain.fraud import cases as C
    from app.domain.fraud import ml
    from app.domain.fraud.sanctions import similarity
    from app.models.fraud import FraudCase, FraudCaseLink, FraudCaseNote, SanctionsListEntry, ScreeningHit
    from app.models.identity import Company
    from app.models.payments import Payee, Payment

    # models: global gradient boosting + per-company isolation forest from their own history
    ml.train_global()
    import math

    for co in s.scalars(select(Company).where(Company.parent_company_id.is_(None))).all():
        pays = s.scalars(select(Payment).where(Payment.company_id == co.id, Payment.status == "COMPLETED").limit(2500)).all()
        logs = [math.log1p(float(p.base_amount or 0)) for p in pays]
        mean = sum(logs) / len(logs) if logs else 8.0
        std = (sum((x - mean) ** 2 for x in logs) / len(logs)) ** 0.5 if logs else 1.2
        rows = [ml.feature_vector(float(p.base_amount or 0), mean, std, p.created_at.hour if p.created_at else 11, p.created_at.weekday() if p.created_at else 2, p.rail, rng.uniform(30, 900), p.international,
                                  rng.uniform(40, 700), False, 0) for p in pays]
        ml.train_company(co.id, rows)
    W = ctx["W"]
    now = utcnow()
    nid = 0

    def number() -> str:
        nonlocal nid
        nid += 1
        return f"FC-{today_year}-{nid:05d}"

    today_year = clock.today().year
    bank_users = [uid for login, uid in W["staff"].items() if login.startswith(("fraud", "analyst", "compliance"))] or list(W["staff"].values()) or [None]
    # cases for payments held for fraud/callback; sanctions hits for held sanctions payments
    held = s.scalars(select(Payment).where(Payment.status == "ON_HOLD", Payment.hold_type.in_(("fraud", "callback", "sanctions")))).all()
    n_cases = 0
    entries = s.scalars(select(SanctionsListEntry)).all()
    for p in held:
        if p.hold_type == "sanctions":
            e = rng.choice(entries)
            p.payee_name = p.payee_name if similarity(p.payee_name or "", e.name) >= 88 else e.name.replace("LLC", "Ltd")
            s.add(ScreeningHit(id=uuid7(), company_id=p.company_id, object_type="payment", object_id=p.id, matched_text=p.payee_name[:200], party_role="beneficiary", entry_id=e.id, entry_name=e.name,
                               list_name=e.list_name, score=rng.randint(89, 99), status="open"))
            continue
        top = rng.sample(["payee_bank_changed", "new_payee_large", "after_hours", "new_device_geo", "round_amount"], 2)
        texts = {"payee_bank_changed": "This payee's bank details changed 2 days ago.", "new_payee_large": "A new payee with a large amount.", "after_hours": "The payment was started outside normal working hours.",
                 "new_device_geo": "The session looks unusual: a new device or a location far from the last sign-in.", "round_amount": "A large round-number amount."}
        pts = {"payee_bank_changed": 420, "new_payee_large": 260, "after_hours": 120, "new_device_geo": 250, "round_amount": 70}
        p.risk_factors_json = [{"rule": r, "name": r.replace("_", " ").title(), "points": pts[r], "reason": texts[r], "client_visible": True, "detail": {}, "action": "score"} for r in top] + [
            {"rule": "ml_anomaly", "name": "Anomaly model", "points": rng.randint(40, 120), "reason": "The payment pattern is unusual compared with this company's history.", "client_visible": True, "detail": {}, "action": "score"}]
        p.risk_score = min(1000, sum(f["points"] for f in p.risk_factors_json))
        p.risk_band = next(b[0] for b in R.RISK_BANDS if b[1] <= p.risk_score <= b[2])
        cid = uuid7()
        sev = C._severity(p.risk_score)
        s.add(FraudCase(id=cid, company_id=p.company_id, case_number=number(), type="bec" if "payee_bank_changed" in top else "account_takeover", severity=sev, status="open",
                        summary=f"{p.reference} held, score {p.risk_score}. " + " ".join(texts[r] for r in top), sla_due_at=now + timedelta(hours=rng.choice([-1, 1, 3, 6])), source="hold", callback_status="pending"))
        s.flush()
        s.add(FraudCaseLink(case_id=cid, object_type="payment", object_id=p.id))
        s.add(FraudCaseNote(id=uuid7(), case_id=cid, author_type="system", body=f"Case opened (hold). Score {p.risk_score}.", internal=True))
        p.fraud_case_id = cid
        n_cases += 1
    # historical cases in every status
    pays = s.scalars(select(Payment).where(Payment.status == "COMPLETED", Payment.company_id.in_(list(W["companies"].values()))).limit(400)).all()
    statuses = ["investigating", "client_contacted", "recovered", "closed_loss", "closed_no_loss", "closed_no_loss", "closed_loss", "investigating"]
    types = C.CASE_TYPES
    for i in range(16):
        if not pays:
            break
        p = rng.choice(pays)
        st = rng.choice(statuses)
        loss = p.amount if st != "closed_no_loss" else Decimal(0)
        rec = (loss * Decimal("0.6")).quantize(Decimal("0.01")) if st == "recovered" else Decimal(0)
        cid = uuid7()
        created = now - timedelta(days=rng.randint(2, 90))
        s.add(FraudCase(id=cid, company_id=p.company_id, case_number=number(), type=rng.choice(types), severity=rng.choice(["medium", "high", "high", "critical"]), status=st, loss_amount=loss, recovered_amount=rec,
                        summary=f"Suspected fraud on {p.reference} to {p.payee_name}.", source=rng.choice(["client", "analyst", "positive_pay", "hold"]), sla_due_at=created + timedelta(hours=8), created_at=created, updated_at=created,
                        assignee_id=rng.choice(bank_users), callback_status=rng.choice([None, "confirmed", "not_confirmed"])))
        s.flush()
        s.add(FraudCaseLink(case_id=cid, object_type="payment", object_id=p.id))
        s.add(FraudCaseNote(id=uuid7(), case_id=cid, author_type="system", body="Case opened.", internal=True))
        s.add(FraudCaseNote(id=uuid7(), case_id=cid, author_type="bank", body="We are reviewing this with the receiving bank and will update you.", internal=False))
        n_cases += 1
    # near-miss payees that hit the sanctions lists, for the compliance queue
    nw_id = W["companies"].get("northwind")
    for e in rng.sample(entries, k=min(3, len(entries))):
        if nw_id is None:
            break
        variant = e.name.replace("LLC", "L.L.C.").replace("Ltd", "Limited")
        py = Payee(id=uuid7(), company_id=nw_id, name=variant, type="business", status="active", country=e.country or "US", screening_status="review", tags_json=["review"])
        s.add(py)
        s.flush()
        s.add(ScreeningHit(id=uuid7(), company_id=nw_id, object_type="payee", object_id=py.id, matched_text=variant, party_role="payee", entry_id=e.id, entry_name=e.name, list_name=e.list_name,
                           score=rng.randint(90, 98), status="open"))
    s.flush()
    ctx["ops_stats"]["fraud"] = {"cases": n_cases, "held": len(held)}


def _liquidity(s: Session, rng: random.Random, ctx: dict) -> None:
    """Sweep structures (ZBA, target balance, concentration, investment, loan), manual forecast entries, today's cash adjustments."""
    from app.models.ops import CashAdjustment, ForecastEntry, SweepRule, SweepStructure

    accounts = ctx["accounts"]
    by_id = {a["id"]: a for a in accounts}
    n_rules = 0
    masters: dict[str, list[dict]] = {}
    for a in accounts:
        if a["parent_id"] and a["status"] == "open" and a["subtype"] in ("zba_sub", "target_balance_sub", "cda_funding", "sweep_investment_mmf") and a["parent_id"] in by_id:
            masters.setdefault(a["parent_id"], []).append(a)
    for mid, subs in masters.items():
        m = by_id[mid]
        st = SweepStructure(id=uuid7(), company_id=m["company_id"], name=f"{m['nick'] or 'Master'} structure", master_account_id=mid, structure_type="zba" if subs[0]["subtype"] == "zba_sub" else "mixed", active=True)
        s.add(st)
        s.flush()
        for sub in subs:
            typ, direction, target, thr = {"zba_sub": ("zba", "both", None, None), "target_balance_sub": ("target", "both", Decimal(sub["target"] or 75000), None),
                                           "cda_funding": ("target", "from_master", Decimal(25000), None), "sweep_investment_mmf": ("investment", "both", Decimal(500000), None)}[sub["subtype"]]
            if sub["currency"] != m["currency"]:
                continue
            s.add(SweepRule(id=uuid7(), company_id=m["company_id"], structure_id=st.id, master_account_id=mid, sub_account_id=sub["id"], type=typ, target=target, threshold=thr, direction=direction, schedule="daily", active=True))
            n_rules += 1
    # threshold sweep and a loan sweep for Northwind
    nw = [a for a in accounts if a["ckey"] == "northwind" and a["status"] == "open" and a["currency"] == "USD"]
    ops = [a for a in nw if a["subtype"] == "operating"]
    rev = [a for a in accounts if a["ckey"].startswith("northwind") and a["subtype"] == "revolver" and a["status"] == "open" and a["currency"] == "USD"]
    if len(ops) >= 2:
        st = SweepStructure(id=uuid7(), company_id=ops[0]["company_id"], name="Operating threshold sweep", master_account_id=ops[0]["id"], structure_type="target", active=True)
        s.add(st)
        s.flush()
        s.add(SweepRule(id=uuid7(), company_id=ops[0]["company_id"], structure_id=st.id, master_account_id=ops[0]["id"], sub_account_id=ops[1]["id"], type="threshold", threshold=Decimal(2_000_000), direction="to_master", active=False))
        n_rules += 1
    if ops and rev:
        st = SweepStructure(id=uuid7(), company_id=ops[0]["company_id"], name="Revolver paydown", master_account_id=ops[0]["id"], structure_type="loan", active=True)
        s.add(st)
        s.flush()
        s.add(SweepRule(id=uuid7(), company_id=ops[0]["company_id"], structure_id=st.id, master_account_id=ops[0]["id"], sub_account_id=rev[0]["id"], type="loan", target=Decimal(1_500_000), direction="to_master", active=False))
        n_rules += 1
    # manual forecast entries and adjustments
    today = clock.today()
    nw_id = ctx["W"]["companies"]["northwind"]
    ents = ctx["W"]["entities"].get("northwind", [None])
    cats = [("Tax payment", -1), ("Customer receipt", 1), ("Capital expenditure", -1), ("Bonus payout", -1), ("Insurance premium", -1), ("Asset sale proceeds", 1)]
    for i in range(14):
        cat, sign = rng.choice(cats)
        s.add(ForecastEntry(id=uuid7(), company_id=nw_id, entity_id=rng.choice(ents), currency="USD", date=(today + timedelta(days=rng.randint(3, 85))).isoformat(), category=cat, amount=Decimal(sign * rng.randint(40, 900) * 1000),
                            source="manual", description=f"{cat} (planned)", scenario="base"))
    for a in rng.sample(ops, k=min(3, len(ops))):
        s.add(CashAdjustment(id=uuid7(), company_id=a["company_id"], account_id=a["id"], business_date=today.isoformat(), label=rng.choice(["Expected customer wire (confirmed)", "Tax deposit planned", "Bonus funding"]),
                             amount=Decimal(rng.choice([-1, 1]) * rng.randint(50, 400) * 1000), currency="USD"))
    s.flush()
    ctx["ops_stats"]["liquidity"] = {"sweep_rules": n_rules}


def _receivables(s: Session, rng: random.Random, ctx: dict) -> None:  # noqa: C901
    """Lockbox batches with exceptions, RDC deposits, virtual accounts and open invoices."""
    from app.models.ops import LockboxBatch, LockboxItem, OpenInvoice, RdcDeposit, RdcItem, VirtualAccount

    accounts = ctx["accounts"]
    today = clock.today()
    payers = names.VENDORS
    n_items = 0
    for a in accounts:
        if a["subtype"] not in ("lockbox_wholesale", "lockbox_retail") or a["status"] != "open":
            continue
        for back in range(0, 30):
            d = today - timedelta(days=back)
            if d.weekday() >= 5:
                continue
            bn = 1
            cnt = rng.randint(8, 40) if a["subtype"] == "lockbox_wholesale" else rng.randint(20, 90)
            b = LockboxBatch(id=uuid7(), company_id=a["company_id"], account_id=a["id"], lockbox_number=f"LB{a['last4']}", batch_date=d.isoformat(), batch_number=f"{bn:03d}", item_count=cnt, total=Decimal(0), exception_count=0)
            s.add(b)
            s.flush()
            tot, exc = Decimal(0), 0
            for seq in range(1, cnt + 1):
                amt = Decimal(rng.randint(150, 48000)) + Decimal(rng.randint(0, 99)) / 100
                r = rng.random()
                st = "matched" if r < 0.86 else ("missing" if r < 0.94 else "unmatched")
                invs = [f"INV-{rng.randint(10000, 99999)}" for _ in range(rng.choice([1, 1, 2, 3]))] if st == "matched" else []
                dec = None
                if st != "matched":
                    if back > 0:
                        dec = rng.choice(["apply", "apply", "reject"])
                    else:
                        exc += 1
                s.add(LockboxItem(id=uuid7(), company_id=a["company_id"], batch_id=b.id, sequence=seq, payer_name=rng.choice(payers), check_number=str(rng.randint(1000, 99999)), amount=amt, invoice_numbers=invs,
                                  remittance_status=st, decision=dec, decision_note="Applied to oldest invoice" if dec == "apply" else ("Not our customer" if dec == "reject" else None)))
                tot += amt
                n_items += 1
            b.total, b.exception_count = tot, exc
    for a in accounts:
        if a["subtype"] != "deposit_only" or a["status"] != "open":
            continue
        for i in range(rng.randint(3, 8)):
            d = today - timedelta(days=rng.randint(0, 25))
            dep = RdcDeposit(id=uuid7(), company_id=a["company_id"], account_id=a["id"], deposit_date=d.isoformat(), total=Decimal(0), item_count=0, status=rng.choice(["accepted", "accepted", "accepted", "review"]), reference=f"RDC-S{a['last4']}{i}")
            s.add(dep)
            s.flush()
            tot = Decimal(0)
            k = rng.randint(1, 6)
            for j in range(k):
                amt = Decimal(rng.randint(100, 9000))
                mismatch = rng.random() < 0.1
                tot += amt
                s.add(RdcItem(id=uuid7(), company_id=a["company_id"], deposit_id=dep.id, check_number=str(rng.randint(1000, 9999)), amount=amt, car_amount=amt, lar_amount=amt + 10 if mismatch else amt, micr="021000021 123456789", duplicate=False,
                              status="review" if mismatch else "accepted"))
            dep.total, dep.item_count = tot, k
    ops = [a for a in accounts if a["ckey"].startswith("northwind") and a["subtype"] in ("operating", "lockbox_wholesale") and a["status"] == "open" and a["currency"] == "USD"]
    for a in ops[:4]:
        for i in range(8):
            s.add(VirtualAccount(id=uuid7(), company_id=a["company_id"], parent_account_id=a["id"], virtual_number=f"{a['last4']}{i + 1:06d}{rng.randint(10, 99)}", name=f"{rng.choice(payers)} receivables", purpose="Customer collections",
                                 reference=f"CUST-{rng.randint(1000, 9999)}", status="active", balance=Decimal(rng.randint(0, 90000)), received_ytd=Decimal(rng.randint(10000, 900000))))
    nw = ctx["W"]["companies"]["northwind"]
    for i in range(45):
        s.add(OpenInvoice(id=uuid7(), company_id=nw, invoice_number=f"INV-{20000 + i}", customer_name=rng.choice(payers), amount=Decimal(rng.randint(500, 60000)), currency="USD", due_date=(today + timedelta(days=rng.randint(-20, 40))).isoformat(), status="open"))
    s.flush()
    ctx["ops_stats"]["receivables"] = {"lockbox_items": n_items}


def _ensure_below_target(s: Session, ctx: dict) -> None:
    """The demo always has one target-balance account that is under its target, so the 'below target' filter, alert and sweep have something to show."""
    from app.models.accounts import Account, AccountBalance
    from sqlalchemy import select

    accts = s.scalars(select(Account).where(Account.target_balance.is_not(None), Account.status == "open").order_by(Account.id)).all()
    if not accts:
        return
    bals = {a.id: s.get(AccountBalance, a.id) for a in accts}
    if any(b is not None and b.current_ledger < a.target_balance for a in accts if (b := bals[a.id]) is not None):
        return
    a = accts[0]
    b = bals[a.id]
    if b is not None:
        low = (a.target_balance * Decimal("0.62")).quantize(Decimal("0.01"))
        b.current_ledger = b.opening_ledger = low
        if hasattr(b, "current_available"):
            b.current_available = b.opening_available = low


def _credit(s: Session, rng: random.Random, ctx: dict) -> None:
    """Loans, revolvers and letters of credit with schedules; live balances come from the loan accounts."""
    from sqlalchemy import select

    from app.models.accounts import AccountBalance
    from app.models.ops import Loan, LoanSchedule

    _ensure_below_target(s, ctx)

    today = clock.today()
    for a in ctx["accounts"]:
        if a["subtype"] not in ("term_loan", "revolver") or a["status"] != "open":
            continue
        bal = s.get(AccountBalance, a["id"])
        principal = abs(bal.current_ledger) if bal and bal.current_ledger else Decimal(rng.randint(500, 5000)) * 1000
        rev = a["subtype"] == "revolver"
        limit = (principal * Decimal("1.6")).quantize(Decimal("1")) if rev else None
        rate = Decimal(str(round(rng.uniform(0.055, 0.092), 4)))
        l = Loan(id=uuid7(), company_id=a["company_id"], account_id=a["id"], loan_type="revolver" if rev else "term", principal=principal, original_principal=principal * (Decimal(1) if rev else Decimal("1.4")), credit_limit=limit,
                 available_credit=(limit - principal) if limit else None, rate=rate, rate_index="SOFR + 2.25%" if rev else "Fixed", accrued_interest=(principal * rate / 12).quantize(Decimal("0.01")),
                 maturity_date=(today + timedelta(days=365 * rng.randint(2, 6))).isoformat(), next_due_date=(today + timedelta(days=rng.randint(3, 25))).isoformat(), next_due_amount=(principal / 60 + principal * rate / 12).quantize(Decimal("0.01")),
                 status="active", name=a["nick"] or "Loan")
        s.add(l)
        s.flush()
        if not rev:
            bal_left = principal
            pm = (principal / 60).quantize(Decimal("0.01"))
            for k in range(1, 61):
                i = (bal_left * rate / 12).quantize(Decimal("0.01"))
                bal_left = max(bal_left - pm, Decimal(0))
                due = today + timedelta(days=30 * (k - 12))
                s.add(LoanSchedule(loan_id=l.id, seq=k, due_date=due.isoformat(), principal=pm, interest=i, balance=bal_left, paid=due < today))
    nw = ctx["W"]["companies"]["northwind"]
    ref = [a for a in ctx["accounts"] if a["ckey"].startswith("northwind") and a["status"] == "open"][:1]
    for i, (ben, amt) in enumerate((("Shenzhen Components Ltd", 850000), ("Rhine Machinery GmbH", 420000), ("Pacific Steel Trading", 1200000))):
        if ref:
            s.add(Loan(id=uuid7(), company_id=nw, account_id=ref[0]["id"], loan_type="lc", principal=Decimal(amt), original_principal=Decimal(amt), credit_limit=Decimal(amt), available_credit=Decimal(0), rate=Decimal("0.0125"), rate_index="Fee",
                       accrued_interest=Decimal(0), maturity_date=(today + timedelta(days=90 + i * 60)).isoformat(), next_due_date=None, next_due_amount=None, status="active", lc_beneficiary=ben, lc_expiry=(today + timedelta(days=90 + i * 60)).isoformat(), name=f"L/C {ben.split()[0]}"))
    s.flush()
    _ = select


def _cards(s: Session, rng: random.Random, ctx: dict) -> None:
    from app.models.ops import Card, CardProgram, CardTransaction

    today = utcnow()
    mcc = [("5411", "Grocery"), ("5812", "Restaurant"), ("4511", "Airline"), ("7011", "Hotel"), ("5734", "Software"), ("5541", "Fuel"), ("5943", "Office supplies"), ("7995", "Gambling"), ("6010", "Cash advance")]
    holders = ["Avery Quinn", "Blake Rivera", "Casey Morgan", "Drew Patel", "Emery Stone", "Finley Cruz", "Gray Hudson", "Harper Lane", "Indigo Park", "Jordan Wells", "Kendall Ross", "Logan Shaw"]
    for a in ctx["accounts"]:
        if a["subtype"] != "commercial_card" or a["status"] != "open":
            continue
        prog = CardProgram(id=uuid7(), company_id=a["company_id"], name=f"{a['nick']} programme", credit_limit=Decimal(750000), statement_balance=Decimal(0), spend_mtd=Decimal(0), payment_account_id=a["id"])
        s.add(prog)
        s.flush()
        sm, stmt_bal = Decimal(0), Decimal(0)
        for h in rng.sample(holders, k=rng.randint(6, 12)):
            st = rng.choices(["active", "suspended", "closed", "pending_issue"], [80, 6, 6, 8])[0]
            c = Card(id=uuid7(), company_id=a["company_id"], program_id=prog.id, holder_name=h, last4=f"{rng.randint(0, 9999):04d}", card_type="physical", status=st, credit_limit=Decimal(rng.choice([5000, 10000, 25000, 50000])),
                     spend_mtd=Decimal(0), mcc_blocks=["7995", "6010"] if rng.random() < 0.6 else [], single_use=False, expires=f"{rng.randint(1, 12):02d}/{rng.randint(27, 30)}")
            s.add(c)
            s.flush()
            if st in ("active", "suspended"):
                for _ in range(rng.randint(8, 30)):
                    m, name = rng.choice(mcc)
                    amt = Decimal(rng.randint(8, 2400)) + Decimal(rng.randint(0, 99)) / 100
                    declined = m in c.mcc_blocks
                    at = today - timedelta(days=rng.randint(0, 40), hours=rng.randint(0, 20))
                    s.add(CardTransaction(id=uuid7(), company_id=a["company_id"], card_id=c.id, at=at, merchant=f"{name} #{rng.randint(100, 999)}", mcc=m, amount=amt, currency="USD", status="declined" if declined else "posted",
                                          flagged=rng.random() < 0.02))
                    if not declined and at.month == today.month:
                        c.spend_mtd += amt
                        sm += amt
                    if not declined:
                        stmt_bal += amt if at.month != today.month else Decimal(0)
        prog.spend_mtd, prog.statement_balance = sm, stmt_bal
    s.flush()
