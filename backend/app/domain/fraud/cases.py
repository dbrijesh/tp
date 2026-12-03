"""Fraud cases (FRD-06..08, FRD-10), call-back verification (FRD-05) and the company security score (FRD-15)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.accounts import Account, Transaction
from app.models.fraud import FraudCase, FraudCaseLink, FraudCaseNote
from app.models.identity import Company, User
from app.models.payments import Payment

CASE_TYPES = ["bec", "account_takeover", "check_fraud", "ach_fraud", "insider", "mule"]
CASE_STATUSES = ["open", "investigating", "client_contacted", "recovered", "closed_loss", "closed_no_loss"]
OPEN = ("open", "investigating", "client_contacted")
SLA_HOURS = {"critical": 2, "high": 4, "medium": 8, "low": 24}
TRANSITIONS = {"open": {"investigating", "client_contacted", "closed_no_loss"}, "investigating": {"client_contacted", "recovered", "closed_loss", "closed_no_loss"},
               "client_contacted": {"investigating", "recovered", "closed_loss", "closed_no_loss"}, "recovered": {"closed_loss", "closed_no_loss"}, "closed_loss": set(), "closed_no_loss": set()}


async def _number(s: AsyncSession) -> str:
    n = (await s.scalar(select(func.count()).select_from(FraudCase))) or 0
    return f"FC-{clock.today().year}-{n + 1:05d}"


def _severity(score: int) -> str:
    return "critical" if score >= 750 else "high" if score >= 500 else "medium" if score >= 250 else "low"


async def open_case(s: AsyncSession, company_id: str, ctype: str, source: str, summary: str, severity: str = "medium", links: list[tuple[str, str]] | None = None, scenario: str | None = None,
                    created_by: str | None = None, loss: Decimal = Decimal(0), callback: bool = False) -> FraudCase:
    c = FraudCase(id=uuid7(), company_id=company_id, case_number=await _number(s), type=ctype, severity=severity, status="open", summary=summary, source=source, scenario=scenario,
                  sla_due_at=utcnow() + timedelta(hours=SLA_HOURS.get(severity, 8)), loss_amount=loss, created_by=created_by, callback_status="pending" if callback else None)
    s.add(c)
    await s.flush()
    for ot, oid in links or []:
        s.add(FraudCaseLink(case_id=c.id, object_type=ot, object_id=oid))
    s.add(FraudCaseNote(id=uuid7(), case_id=c.id, author_type="system", body=f"Case opened ({source}). {summary}", internal=True))
    return c


async def open_for_hold(s: AsyncSession, p: Payment, risk: dict, ctx=None) -> FraudCase:
    """FRD-06: a case is created from a fraud hold. FRD-05/10: a call-back task and an out-of-band confirmation are issued."""
    existing = await s.scalar(select(FraudCaseLink.case_id).join(FraudCase, FraudCase.id == FraudCaseLink.case_id).where(FraudCaseLink.object_type == "payment", FraudCaseLink.object_id == p.id, FraudCase.status.in_(OPEN)))
    if existing:
        return await s.get(FraudCase, existing)
    top = [f for f in risk["factors"] if f["points"] > 0][:3]
    ctype = "mule" if any(f["rule"] == "mule_account" for f in top) else "bec" if any(f["rule"] == "payee_bank_changed" for f in top) else "account_takeover" if any(f["rule"] == "new_device_geo" for f in top) else "ach_fraud" if p.rail.startswith("ach") else "bec"
    c = await open_case(s, p.company_id, ctype, "hold", f"{p.reference} ({p.amount:,.2f} {p.currency} to {p.payee_name}) held, score {risk['score']}. " + " ".join(f["reason"] for f in top), _severity(risk["score"]),
                        [("payment", p.id)], callback=True)
    p.fraud_case_id = c.id
    await _out_of_band(s, p, c)
    return c


async def _out_of_band(s: AsyncSession, p: Payment, case: FraudCase) -> None:
    """FRD-10: registered user (the creator) gets a simulated push/SMS/email to confirm or deny. Link shows in /dev/mailbox."""
    uid = p.created_by
    await alerts.emit(s, "pay.held_fraud", p.company_id, title=f"Confirm payment {p.reference}", body=f"A payment of {p.amount:,.2f} {p.currency} to {p.payee_name} is held for a security check. "
                      f"If you made it, confirm in the portal under Fraud & Positive Pay. If not, deny it.", link=f"/fraud/held/{p.id}", user_id=uid, severity="critical", dedupe_key=f"oob-{p.id}",
                      force_channels=["in_app", "email", "sms"])


async def record_callback(s: AsyncSession, ctx, case: FraudCase, outcome: str, note: str | None = None, contact: str | None = None) -> FraudCase:
    """FRD-05: analyst records the call-back outcome. confirmed -> release; not_confirmed -> cancel payment and escalate."""
    from app.domain.payments import service as pay
    from app.domain.payments import statemachine as sm

    if outcome not in ("confirmed", "not_confirmed"):
        raise AppError("VALIDATION_ERROR", "Outcome must be confirmed or not_confirmed.")
    if case.callback_status not in ("pending", None):
        raise AppError("ALREADY_ACTIONED", "The call-back outcome is already recorded.")
    case.callback_status = outcome
    s.add(FraudCaseNote(id=uuid7(), case_id=case.id, author_id=ctx.user_id, author_type="bank", body=f"Call-back {outcome.replace('_', ' ')}" + (f" with {contact}" if contact else "") + (f": {note}" if note else ""), internal=True))
    links = (await s.scalars(select(FraudCaseLink).where(FraudCaseLink.case_id == case.id, FraudCaseLink.object_type == "payment"))).all()
    for l in links:
        p = await s.get(Payment, l.object_id)
        if p is None or p.status != "ON_HOLD":
            continue
        if outcome == "confirmed":
            p.hold_type = None
            await sm.transition(s, p, "SCREENING", ctx.user.display_name, "Released after call-back confirmation.", {"case": case.case_number})
            p.risk_factors_json = [*(p.risk_factors_json or []), {"rule": "callback_confirmed", "name": "Call-back confirmed", "points": -1000, "reason": "Confirmed by call-back.", "client_visible": True, "detail": {}}]
            await _bypass_fraud_and_send(s, p)
            await set_status(s, ctx, case, "closed_no_loss", "Confirmed genuine by call-back.")
        else:
            await sm.transition(s, p, "CANCELLED", ctx.user.display_name, "Cancelled: not confirmed by the client.", {"case": case.case_number})
            await set_status(s, ctx, case, "investigating", "Not confirmed: escalate and contact the client.")
            case.severity = "critical"
            case.type = "account_takeover" if case.type == "bec" and False else case.type
    await audit(s, ctx, "fraud.callback", "fraud_case", case.id, after={"outcome": outcome}, company_id=case.company_id)
    return case


async def _bypass_fraud_and_send(s: AsyncSession, p: Payment) -> None:
    """After a confirmed call-back the fraud check is not repeated for this payment."""
    from app.domain.payments import service as pay

    p.behaviour_json = {**(p.behaviour_json or {}), "fraud_cleared": True}
    await pay.screen_and_send(s, p, None)


async def client_decision(s: AsyncSession, ctx, p: Payment, decision: str) -> Payment:
    """FRD-10: the registered user confirms or denies a held payment out-of-band (portal button or link)."""
    from app.domain.payments import statemachine as sm

    if p.status != "ON_HOLD" or p.hold_type not in ("fraud", "callback"):
        raise AppError("INVALID_TRANSITION", "This payment is not waiting for your confirmation.")
    case = await s.get(FraudCase, p.fraud_case_id) if p.fraud_case_id else None
    if decision == "deny":
        await sm.transition(s, p, "CANCELLED", ctx.user.display_name, "You denied this payment. The bank has been told.", {"oob": "denied"}, ctx=ctx)
        if case:
            case.severity, case.status, case.callback_status = "critical", "investigating", "not_confirmed"
            s.add(FraudCaseNote(id=uuid7(), case_id=case.id, author_id=ctx.user_id, author_type="client", body="Client denied the payment out-of-band.", internal=False))
    else:
        if case:
            case.callback_status = "pending"
            s.add(FraudCaseNote(id=uuid7(), case_id=case.id, author_id=ctx.user_id, author_type="client", body="Client confirmed the payment out-of-band. The bank will complete its call-back before release.", internal=False))
    await audit(s, ctx, f"fraud.oob_{decision}", "payment", p.id)
    return p


async def set_status(s: AsyncSession, ctx, case: FraudCase, status: str, note: str | None = None) -> FraudCase:
    if status not in CASE_STATUSES:
        raise AppError("VALIDATION_ERROR", "Unknown case status.")
    if status != case.status and status not in TRANSITIONS.get(case.status, set()):
        raise AppError("INVALID_TRANSITION", f"A case cannot move from {case.status.replace('_', ' ')} to {status.replace('_', ' ')}.")
    old = case.status
    case.status = status
    s.add(FraudCaseNote(id=uuid7(), case_id=case.id, author_id=getattr(ctx, "user_id", None), author_type="bank", body=f"Status {old} -> {status}" + (f": {note}" if note else ""), internal=True))
    return case


async def client_report(s: AsyncSession, ctx, object_type: str, object_id: str, reason: str) -> FraudCase:
    """FRD-06: 'I think this is fraud' on any payment or transaction."""
    if len(reason.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Tell us briefly why you think this is fraud.")
    if object_type == "payment":
        p = await s.get(Payment, object_id)
        if p is None or p.company_id not in ctx.company_ids:
            raise AppError("NOT_FOUND", "Payment not found.")
        loss, ctype, cid = p.amount, "bec" if p.rail.startswith(("wire", "ach_credit")) else "ach_fraud", p.company_id
        p.flagged = True
    elif object_type == "transaction":
        t = await s.get(Transaction, object_id)
        a = await s.get(Account, t.account_id) if t else None
        if t is None or a is None or a.company_id not in ctx.company_ids:
            raise AppError("NOT_FOUND", "Transaction not found.")
        loss, cid = t.amount, a.company_id
        ctype = "check_fraud" if t.rail.startswith("check") else "ach_fraud" if t.rail.startswith("ach") else "account_takeover"
        t.flagged = True
    else:
        raise AppError("VALIDATION_ERROR", "Object must be a payment or a transaction.")
    dup = await s.scalar(select(FraudCase.id).join(FraudCaseLink, FraudCaseLink.case_id == FraudCase.id).where(FraudCaseLink.object_id == object_id, FraudCase.status.in_(OPEN)))
    if dup:
        raise AppError("CONFLICT", "A fraud case is already open for this item.")
    c = await open_case(s, cid, ctype, "client", f"Reported by {ctx.user.display_name}: {reason}", "high", [(object_type, object_id)], created_by=ctx.user_id, loss=loss)
    s.add(FraudCaseNote(id=uuid7(), case_id=c.id, author_id=ctx.user_id, author_type="client", body=reason, internal=False))
    if object_type == "payment":
        p.fraud_case_id = c.id
    else:
        t.fraud_case_id = c.id
    await alerts.emit(s, "pay.held_fraud", cid, title=f"Fraud case {c.case_number} opened", body="Thank you. The bank's fraud team is reviewing this and will contact you.", link=f"/fraud/cases/{c.id}", user_id=ctx.user_id)
    await audit(s, ctx, "fraud.reported", object_type, object_id, after={"case": c.case_number})
    return c


# ---- FRD-08 recovery actions
async def recovery_action(s: AsyncSession, ctx, case: FraudCase, action: str, payment_id: str | None = None) -> dict:
    """wire recall (MT192 / camt.056), RTP return request, ACH reversal / R10 guidance."""
    from app.domain.payments import service as pay

    p = await s.get(Payment, payment_id) if payment_id else None
    if action == "wire_recall":
        if p is None or not p.rail.startswith("wire"):
            raise AppError("VALIDATION_ERROR", "Pick a wire payment from this case.")
        r = await pay.recall(s, ctx, p, f"Fraud case {case.case_number}")
        msg = "camt.056" if p.rail == "wire_intl" else "MT192"
        out = {"message": msg, "payment": r.reference, "status": r.status}
    elif action == "rtp_return":
        if p is None or p.rail != "instant":
            raise AppError("VALIDATION_ERROR", "Pick an instant payment from this case.")
        out = {"message": "camt.056 request for return", "payment": p.reference, "status": "requested"}
        p.behaviour_json = {**(p.behaviour_json or {}), "rtp_return_requested": True}
    elif action == "ach_reversal":
        if p is None or not p.rail.startswith("ach"):
            raise AppError("VALIDATION_ERROR", "Pick an ACH payment from this case.")
        r = await pay.reverse_ach(s, ctx, p, f"Fraud case {case.case_number}")
        out = {"message": "ACH reversal file", "payment": r.reference, "status": r.status}
    elif action == "r10_guidance":
        out = {"message": "Guidance", "text": "For an unauthorised ACH debit the client must sign a written statement of unauthorised debit within 60 days. The bank then returns the entry as R10 (consumer) or R29 (corporate)."}
    else:
        raise AppError("VALIDATION_ERROR", "Unknown recovery action.")
    s.add(FraudCaseNote(id=uuid7(), case_id=case.id, author_id=ctx.user_id, author_type="bank", body=f"Recovery action: {action} - {out.get('message')}", internal=True))
    await audit(s, ctx, f"fraud.recovery.{action}", "fraud_case", case.id, after=out, company_id=case.company_id)
    return out


# ---- FRD-15 security score
async def security_score(s: AsyncSession, ctx) -> dict:
    """MFA coverage, dual control, payee cool-off, positive pay coverage; with recommendations."""
    from app.models.identity import MfaFactor
    from app.models.ops import AchFilterRule

    users = (await s.scalars(select(User).where(User.company_id.in_(ctx.company_ids), User.status == "active"))).all()
    ids = [u.id for u in users]
    with_mfa = set((await s.scalars(select(MfaFactor.user_id).where(MfaFactor.user_id.in_(ids)))).all()) if ids else set()
    mfa_pct = round(100 * len(with_mfa) / max(len(users), 1))
    accts = (await s.scalars(select(Account).where(Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.account_type.in_(("demand_deposit", "structured"))))).all()
    pp = sum(1 for a in accts if "positive_pay" in (a.services_json or []) or "reverse_positive_pay" in (a.services_json or []))
    pp_pct = round(100 * pp / max(len(accts), 1))
    af = sum(1 for a in accts if "ach_filter" in (a.services_json or []))
    af_pct = round(100 * af / max(len(accts), 1))
    c = ctx.company
    cs = (c.settings_json or {}) if c else {}
    dual = bool(cs.get("dual_control", True))
    cool = int(cs.get("payee_cool_off_hours", 24)) > 0
    checks = [("mfa", "MFA coverage", mfa_pct, 30, f"{mfa_pct}% of users have MFA enrolled.", "Ask every user to enrol an authenticator app or passkey." if mfa_pct < 100 else None),
              ("dual", "Dual control", 100 if dual else 0, 25, "Payments need a second approver." if dual else "Dual control is off.", None if dual else "Turn on dual control so one person cannot move money alone."),
              ("cooloff", "Payee cool-off", 100 if cool else 0, 15, f"New or changed payees wait {cs.get('payee_cool_off_hours', 24)}h." if cool else "No cool-off for payee changes.", None if cool else "Set a payee cool-off of at least 24 hours."),
              ("pospay", "Positive pay coverage", pp_pct, 20, f"{pp} of {len(accts)} checking accounts use positive pay.", f"Enrol the other {len(accts) - pp} checking accounts in positive pay." if pp_pct < 100 else None),
              ("achfilter", "ACH filter coverage", af_pct, 10, f"{af} of {len(accts)} checking accounts have an ACH filter.", "Add ACH debit filters to remaining accounts." if af_pct < 100 else None)]
    total = round(sum(pct * w / 100 for _k, _n, pct, w, _d, _r in checks))
    _ = AchFilterRule
    return {"score": total, "grade": "A" if total >= 90 else "B" if total >= 75 else "C" if total >= 60 else "D", "checks": [{"key": k, "name": n, "percent": pct, "weight": w, "detail": d, "recommendation": r} for k, n, pct, w, d, r in checks],
            "recommendations": [r for *_x, r in checks if r]}
