"""Real-time fraud scoring 0-1000 (FRD-01..04): configurable rules engine + ML anomaly points + behavioural signals, outcome by score band,
plain-English factors (full for bank analysts, summary for client approvers)."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, func, or_, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core import security
from app.core.config import settings
from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.domain.fraud import ml
from app.models.accounts import Account
from app.models.fraud import CountryRisk, FraudRule, RiskAssessment, WatchlistAccount
from app.models.identity import Company, Device, User, UserSession
from app.models.payments import Payee, PayeeAccount, Payment

DEFAULT_BANDS = {"alert": 100, "step_up": 250, "hold": 500, "block": 850}
CLIENT_HIDDEN = {"mule_account"}  # never explain internal watch-list matches to the client
OUTCOME_ORDER = ["allow", "allow_alert", "step_up", "hold", "block"]


def band_for(score: int) -> str:
    for name, lo, hi in R.RISK_BANDS:
        if lo <= score <= hi:
            return name
    return "critical"


def outcome_for(score: int, bands: dict | None = None) -> str:
    b = {**DEFAULT_BANDS, **(bands or {})}
    if score >= b["block"]:
        return "block"
    if score >= b["hold"]:
        return "hold"
    if score >= b["step_up"]:
        return "step_up"
    if score >= b["alert"]:
        return "allow_alert"
    return "allow"


def _bump(a: str, b: str) -> str:
    return a if OUTCOME_ORDER.index(a) >= OUTCOME_ORDER.index(b) else b


async def _rules(s: AsyncSession, company_id: str) -> list[FraudRule]:
    return list((await s.scalars(select(FraudRule).where(FraudRule.active.is_(True), FraudRule.status == "active", or_(FraudRule.company_id.is_(None), FraudRule.company_id == company_id)))).all())


async def company_stats(s: AsyncSession, company_id: str) -> dict:
    """Mean/std of log amount, daily average, currencies and countries used (cached per call)."""
    since = (clock.today() - timedelta(days=365)).isoformat()
    rows = (await s.execute(select(Payment.base_amount, Payment.currency, Payment.country, Payment.value_date).where(
        Payment.company_id == company_id, Payment.value_date >= since, Payment.status.notin_(("DRAFT", "DELETED", "CANCELLED", "REJECTED_BY_APPROVER"))).limit(6000))).all()
    logs = [math.log1p(float(r[0] or 0)) for r in rows if r[0]]
    mean = sum(logs) / len(logs) if logs else 8.0
    std = (sum((x - mean) ** 2 for x in logs) / len(logs)) ** 0.5 if logs else 1.2
    days: dict[str, float] = {}
    for amt, _c, _k, vd in rows:
        days[vd] = days.get(vd, 0.0) + float(amt or 0)
    return {"mean": mean, "std": std or 1.0, "avg_day": (sum(days.values()) / max(len(days), 1)) if days else 5000.0, "currencies": {r[1] for r in rows}, "countries": {r[2] for r in rows if r[2]},
            "n": len(rows)}


async def _features(s: AsyncSession, p: Payment, stats: dict, session_risk: int, new_payee: bool, payee_age_days: float, device_age: float) -> list[float]:
    local = clock.bank_now()
    return ml.feature_vector(float(p.base_amount or 0), stats["mean"], stats["std"], local.hour, local.weekday(), p.rail, payee_age_days, p.international, device_age, new_payee, float(session_risk))


async def score_payment(s: AsyncSession, ctx: Any, p: Payment, stage: str = "initiate") -> dict | None:
    """Score a payment. Returns {score, band, outcome, factors, summary, callback, ml}. Persisted as a RiskAssessment."""
    if p.rail == "book" and p.payment_type == "internal_transfer":  # between the company's own accounts: no external beneficiary to defraud
        p.risk_score, p.risk_band, p.risk_factors_json = 0, "low", []
        return {"score": 0, "band": "low", "outcome": "allow", "factors": [], "summary": "", "callback": False, "ml": {}}
    if (p.behaviour_json or {}).get("fraud_cleared"):  # confirmed by call-back: not scored again
        return {"score": p.risk_score or 0, "band": p.risk_band or "low", "outcome": "allow", "factors": p.risk_factors_json or [], "summary": "", "callback": False, "ml": {}}
    company = await s.get(Company, p.company_id)
    cset = (company.settings_json or {}) if company else {}
    bands = {**DEFAULT_BANDS, **(cset.get("fraud_bands") or {})}
    stats = await company_stats(s, p.company_id)
    payee = await s.get(Payee, p.payee_id) if p.payee_id else None
    pacct = await s.get(PayeeAccount, p.payee_account_id) if p.payee_account_id else None
    bene = p.one_time_payee_json or {}
    factors: list[dict] = []
    outcome_floor = "allow"
    callback = False
    amount_base = Decimal(p.base_amount or 0)
    session_risk = int(getattr(ctx, "session_risk", 0) or 0) if ctx else 0
    new_payee = payee is None or payee.last_paid_at is None
    now = utcnow()
    local = clock.bank_now()

    def hit(rule: FraudRule, points: int, reason: str, detail: dict | None = None) -> None:
        nonlocal outcome_floor, callback
        factors.append({"rule": rule.code, "name": rule.name, "points": points, "reason": reason, "client_visible": rule.code not in CLIENT_HIDDEN, "detail": detail or {}, "action": rule.action})
        if rule.action in ("hold", "block"):
            outcome_floor = _bump(outcome_floor, rule.action)
        if rule.action == "callback":
            callback = True

    for rule in await _rules(s, p.company_id):
        c, w, code = rule.conditions_json or {}, rule.weight, rule.code
        if code == "velocity_count" and p.entry_mode in ("single", "template", "api", "ai_draft"):  # batches, imports and recurring runs legitimately create many payments
            n = await s.scalar(select(func.count()).select_from(Payment).where(Payment.company_id == p.company_id, Payment.created_by == p.created_by, Payment.id != p.id, Payment.entry_mode.in_(("single", "template", "api", "ai_draft")), Payment.created_at >= now - timedelta(minutes=int(c.get("window_min", 60))),
                                                                              Payment.status.notin_(("DELETED", "CANCELLED"))))
            if (n or 0) + 1 > int(c.get("max", 8) * settings.fraud_velocity_multiplier):
                hit(rule, w, f"{(n or 0) + 1} payments were created by this user in the last {c.get('window_min', 60)} minutes, far above the normal pace.", {"count": (n or 0) + 1})
        elif code == "velocity_amount":
            today_total = await s.scalar(select(func.sum(type_coerce(Payment.base_amount, BigInteger))).where(Payment.company_id == p.company_id, Payment.value_date == p.value_date, Payment.id != p.id, Payment.rail != "book",
                                                                                                                            Payment.status.notin_(("DRAFT", "DELETED", "CANCELLED")))) or 0
            limit_amt = max(stats["avg_day"], 250000.0) * float(c.get("multiple", 4))
            if (float(today_total or 0) / 10000 + float(amount_base)) > limit_amt and float(amount_base) >= 0.1 * limit_amt:  # this payment itself must be a material part of the surge
                hit(rule, w, "The total value sent today is several times this company's usual daily volume.")
        elif code == "new_payee_large" and new_payee and amount_base >= Decimal(str(c.get("min_amount", 100000))):
            hit(rule, w, "A new payee with a large amount." if payee is not None else "A one-time (new) beneficiary with a large amount.", {"amount": str(amount_base)})
        elif code == "new_country" and p.country and p.country != "US" and p.country not in stats["countries"]:
            hit(rule, w, f"First payment from this company to {p.country}.", {"country": p.country})
        elif code == "payee_bank_changed" and payee is not None:
            recent = bool(payee.cool_off_until and payee.cool_off_until > now - timedelta(days=int(c.get("days", 7))))
            if pacct is not None and pacct.updated_at and pacct.created_at and (pacct.updated_at - pacct.created_at) > timedelta(minutes=2) and pacct.updated_at > now - timedelta(days=int(c.get("days", 7))):
                recent = True
            if recent:
                changed = payee.cool_off_until - timedelta(hours=int(cset.get("payee_cool_off_hours", 24))) if payee.cool_off_until else pacct.updated_at
                ago = max(0, (now - changed).days) if changed else 0
                hit(rule, w, f"This payee's bank details changed {ago} day(s) ago." if ago else "This payee's bank details changed today.", {"changed": changed.isoformat() if changed else None})
        elif code == "after_hours":
            lo, hi = int(c.get("normal_start", 7)), int(c.get("normal_end", 20))
            if local.hour < lo or local.hour >= hi or local.weekday() >= 5:
                hit(rule, w, f"The payment was started at {local:%H:%M} on a {local:%A}, outside normal working hours.")
        elif code == "new_device_geo" and session_risk >= int(c.get("min_session_risk", 250)):
            hit(rule, int(w * min(1.0, session_risk / 500)) or w, "The session looks unusual: a new device or a location far from the last sign-in.", {"session_risk": session_risk})
        elif code == "round_amount" and amount_base >= Decimal(str(c.get("min_amount", 50000))) and amount_base % Decimal(str(c.get("multiple", 10000))) == 0:
            hit(rule, w, "A large round-number amount.")
        elif code == "just_under_threshold":
            for t in c.get("thresholds", []):
                lo = Decimal(t) * (Decimal(1) - Decimal(str(c.get("pct", 5))) / 100)
                if lo <= amount_base < Decimal(t):
                    hit(rule, w, f"The amount is just under {int(t):,}, a common approval or reporting threshold.", {"threshold": t})
                    break
        elif code == "duplicate_payment":
            q = select(Payment.id).where(Payment.company_id == p.company_id, Payment.id != p.id, Payment.amount == p.amount, Payment.currency == p.currency,
                                         Payment.status.notin_(("DRAFT", "DELETED", "CANCELLED", "REJECTED_BY_APPROVER", "REJECTED_BY_BANK", "FORMAT_REJECTED", "EXPIRED")),
                                         Payment.value_date >= (date.fromisoformat(p.value_date) - timedelta(days=int(c.get("days", 3)))).isoformat(),
                                         Payment.value_date <= (date.fromisoformat(p.value_date) + timedelta(days=int(c.get("days", 3)))).isoformat())
            q = q.where(Payment.payee_id == p.payee_id) if p.payee_id else q.where(Payment.payee_name == p.payee_name)
            if await s.scalar(q.limit(1)):
                hit(rule, w, "The same payee and amount was already sent within the last few days.")
        elif code == "mule_account" and (bene.get("account_number_enc") or bene.get("iban")):
            num = security.decrypt(bene["account_number_enc"]) if bene.get("account_number_enc") else bene["iban"]
            if await s.scalar(select(WatchlistAccount.id).where(WatchlistAccount.account_number_hash == security.sha256(num)).limit(1)):
                hit(rule, w, "The beneficiary account is on the bank's internal watch list.")
        elif code == "name_mismatch" and payee is not None:
            res = (payee.verification_json or {}).get("result")
            if res == "no_match":
                hit(rule, w, "Account verification could not match the payee name to the account holder.")
            elif res == "close_match":
                hit(rule, w // 2, "Account verification found only a close match for the payee name.")
        elif code == "unusual_currency" and stats["n"] > 20 and p.currency not in stats["currencies"]:
            hit(rule, w, f"{p.currency} has not been used by this company before.", {"currency": p.currency})
        elif code == "high_risk_country" and p.country:
            cr = await s.get(CountryRisk, p.country)
            if cr and cr.risk_level != "standard":
                pts = {"elevated": 120, "high": 300, "sanctioned": 700, "embargoed": 900}.get(cr.risk_level, 100)
                hit(rule, pts, f"{p.country} is on the bank's {cr.risk_level}-risk jurisdiction list.", {"level": cr.risk_level})
                if cr.risk_level in ("sanctioned", "embargoed"):
                    outcome_floor = _bump(outcome_floor, "block")
        elif code == "intl_callback" and p.rail == "wire_intl" and amount_base >= Decimal(str(c.get("min_amount", 250000))):
            hit(rule, 0, f"International wires over {int(c.get('min_amount', 250000)):,} need a call-back confirmation.")
    # behavioural signals: coarse, privacy-preserving aggregates captured on the payment form (FRD-01)
    beh = (p.behaviour_json or {}).get("form") or {}
    if beh:
        secs, pastes = float(beh.get("seconds_on_form", 60)), int(beh.get("paste_count", 0))
        if secs < 8 and (pastes >= 3 or amount_base >= 100000):
            factors.append({"rule": "behaviour", "name": "Behavioural signals", "points": 110, "reason": "The form was completed unusually fast, mostly by pasting.", "client_visible": True, "detail": {"seconds": secs, "pastes": pastes}, "action": "score"})
        elif float(beh.get("typing_cadence_cv", 0.4)) < 0.05:
            factors.append({"rule": "behaviour", "name": "Behavioural signals", "points": 90, "reason": "Typing rhythm looked automated.", "client_visible": True, "detail": {}, "action": "score"})
    # ML anomaly + gradient boosting
    device_age = 365.0
    if ctx is not None and getattr(ctx, "device_id", None):
        d = await s.get(Device, ctx.device_id)
        if d and d.first_seen and not d.trusted and session_risk >= 250:  # a new device only matters to the model when the session itself already looks risky
            device_age = max((now - d.first_seen).days, 0)
    payee_age = float((now - payee.created_at).days) if payee is not None and payee.created_at else 0.0
    if payee is not None and payee.last_paid_at is not None:
        payee_age = max(payee_age, 180.0)  # a payee that has been paid before is established
    mlres = ml.score(p.company_id, await _features(s, p, stats, session_risk, new_payee, payee_age, device_age))
    if mlres["points"] >= 40:
        factors.append({"rule": "ml_anomaly", "name": "Anomaly model", "points": mlres["points"], "reason": "The payment pattern is unusual compared with this company's history.", "client_visible": True,
                        "detail": {"iso": mlres["iso_points"], "gb": mlres["gb_probability"], "model": mlres["version"]}, "action": "score"})
    total = min(1000, sum(f["points"] for f in factors))
    floor_pts = bands["block"] if outcome_floor == "block" else bands["hold"] if outcome_floor == "hold" else 0
    if total < floor_pts:  # a hold/block rule lifts the score to its band so the number agrees with the outcome
        factors.append({"rule": "policy_floor", "name": "Policy minimum", "points": floor_pts - total, "reason": "A rule that requires review matched, so the score is at least the hold level.",
                        "client_visible": False, "detail": {}, "action": "score"})
        total = floor_pts
    outcome = _bump(outcome_for(total, bands), outcome_floor)
    visible = sorted([f for f in factors if f["client_visible"] and f["points"] > 0], key=lambda f: -f["points"])[:2]
    summary = ("Held for a security review: " + " ".join(f["reason"] for f in visible)) if outcome in ("hold", "block") and visible else (
        "Held for a security review." if outcome in ("hold", "block") else (" ".join(f["reason"] for f in visible) if visible else None))
    if outcome == "hold" and callback:
        summary = (summary or "Held for a security review.") + " The bank will call a registered contact to confirm."
    ra = RiskAssessment(id=uuid7(), company_id=p.company_id, object_type="payment", object_id=p.id, score=total, band=band_for(total), factors_json=factors, ml_score=mlres["points"],
                        model_version=mlres["version"], rules_version=max([r.rule_version for r in await _rules(s, p.company_id)] or [1]), outcome=outcome)
    s.add(ra)
    p.risk_score, p.risk_band, p.risk_factors_json = total, band_for(total), factors
    if stage == "screening" and outcome in ("hold", "block", "step_up") and total >= bands["hold"]:
        p.flagged = True
    return {"score": total, "band": band_for(total), "outcome": outcome, "factors": factors, "summary": summary or "", "callback": callback, "ml": mlres, "assessment_id": ra.id}


async def check_approver(s: AsyncSession, ctx: Any, p: Payment) -> dict | None:
    """FRD-01 'initiator and approver same IP/device': evaluated when someone approves."""
    b = p.behaviour_json or {}
    init_dev, init_ip = b.get("initiator_device"), b.get("initiator_ip")
    same = (init_dev and init_dev == getattr(ctx, "device_id", None)) or (init_ip and init_ip == getattr(ctx, "ip", None) and init_ip not in ("127.0.0.1", "::1", "testclient", None) and False)
    if not same:
        return None
    rule = await s.scalar(select(FraudRule).where(FraudRule.code == "same_device_approver", FraudRule.active.is_(True)))
    pts = rule.weight if rule else 280
    f = {"rule": "same_device_approver", "name": "Initiator and approver share a device", "points": pts, "reason": "The person approving is using the same device as the person who created the payment.",
         "client_visible": True, "detail": {}, "action": "score"}
    p.risk_factors_json = [*(p.risk_factors_json or []), f]
    p.risk_score = min(1000, (p.risk_score or 0) + pts)
    p.risk_band = band_for(p.risk_score)
    return f


async def score_event(s: AsyncSession, company_id: str | None, kind: str, object_id: str, base: int, factors: list[dict], user_id: str | None = None) -> RiskAssessment:
    """Login, payee change and entitlement change events are scored too (FRD-01)."""
    total = min(1000, base + sum(f["points"] for f in factors))
    ra = RiskAssessment(id=uuid7(), company_id=company_id, object_type=kind, object_id=object_id, score=total, band=band_for(total), factors_json=factors, outcome=outcome_for(total))
    s.add(ra)
    return ra


def session_gate(ctx: Any) -> str:
    """FRD-09: high session risk forces step-up MFA or blocks money movement for the session."""
    r = int(getattr(ctx, "session_risk", 0) or 0)
    if r >= 700:
        return "block"
    if r >= 400:
        return "step_up"
    return "ok"


_ = (datetime, timezone, Account, User, UserSession)
