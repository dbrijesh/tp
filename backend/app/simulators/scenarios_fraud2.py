"""Remaining demo fraud scenarios (SPEC 10.1 #3, #5, #6, #7, #8, #10). Each builds real payments or events through the same services as the portal."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.domain.fraud import cases, engine
from app.domain.payees import service as payees
from app.domain.payments import service as pay
from app.models.fraud import FraudCaseLink
from app.models.identity import Device, LoginEvent, User, UserSession
from app.models.payments import Payee, PayeeAccount, Payment
from app.simulators import scenarios_fraud as base
from app.simulators.control import register_scenario
from app.simulators.fx import rates

D = Decimal


async def _wire_payees(s: AsyncSession, ctx, intl: bool, limit: int = 40):  # noqa: ANN001, ANN202
    cands = (await s.scalars(select(Payee).where(Payee.company_id == ctx.company_id, Payee.status == "active", Payee.screening_status == "clear").order_by(func.random()).limit(limit * 3))).all()
    out = []
    for p in cands:
        if "demo" in (p.tags_json or []) or (p.verification_json or {}).get("result") != "match":
            continue
        a = await s.scalar(select(PayeeAccount).where(PayeeAccount.payee_id == p.id, PayeeAccount.active.is_(True)))
        if a is None or "wire_intl" in (a.rail_set or []) != intl and False:
            continue
        rs = a.rail_set or []
        if (intl and "wire_intl" in rs) or (not intl and "wire_domestic" in rs):
            out.append((p, a))
    return out[:limit]


async def _try(s: AsyncSession, ctx, cands, build, behaviour=None):  # noqa: ANN001, ANN202
    last = None
    for payee, acct in cands:
        try:
            async with s.begin_nested():
                body = build(payee, acct)
                pm = await base._drive(s, ctx, body, behaviour)
            return pm, payee
        except AppError as e:
            last = e
    raise AppError("NOT_FOUND", f"No suitable payee for the scenario ({getattr(last, 'message', 'none found')}).")


async def duplicate_wire(s: AsyncSession, p: dict) -> dict:
    """#3: the same payee and amount sent twice within minutes; the second needs an override reason and is held."""
    ctx = await base._ctx(s, p)
    debit = await base._debit(s, ctx, D(500000))
    amount = D(str(p.get("amount", 63250)))
    cands = await _wire_payees(s, ctx, False)

    def build(payee, acct):  # noqa: ANN001, ANN202
        return {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "payee_id": payee.id, "amount": str(amount), "remittance_text": "Invoice 77-2210"}
    first, payee = await _try(s, ctx, cands, build)
    second = await base._drive(s, ctx, build(payee, None))
    return base._out(second, {"first": first.reference, "payee": payee.name})


async def velocity_spike(s: AsyncSession, p: dict) -> dict:
    """#5: many payments created by one user in minutes (the real rule counts per user within the window)."""
    ctx = await base._ctx(s, p, "treasurer2")
    debit = await base._debit(s, ctx, D(5_000_000))
    known = (await s.scalars(select(PayeeAccount).where(PayeeAccount.company_id == ctx.company_id, PayeeAccount.routing_number.is_not(None)).limit(1))).first()
    last = None
    n = int(p.get("count", 12))
    for i in range(n):
        one = {"name": f"Spike Vendor {i + 1}", "type": "business", "routing_number": known.routing_number, "account_number": f"6{uuid7().replace('-', '')[:9]}", "bank_name": known.bank_name, "bank_country": "US"}
        body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "one_time_payee": one, "amount": str(101000 + i * 7), "remittance_text": f"Batch {i + 1}"}
        last = await base._drive(s, ctx, body)
    return base._out(last, {"payments_created": n})


async def structuring(s: AsyncSession, p: dict) -> dict:
    """#6: amounts just under an approval or reporting threshold to a new beneficiary."""
    ctx = await base._ctx(s, p)
    debit = await base._debit(s, ctx, D(500000))
    known = (await s.scalars(select(PayeeAccount).where(PayeeAccount.company_id == ctx.company_id, PayeeAccount.routing_number.is_not(None)).limit(1))).first()
    one = {"name": "Brightline Consulting LLC", "type": "business", "routing_number": known.routing_number, "account_number": f"4{uuid7().replace('-', '')[:9]}", "bank_name": known.bank_name, "bank_country": "US"}
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "one_time_payee": one, "amount": str(p.get("amount", 249500)), "remittance_text": "Consulting retainer"}
    return base._out(await base._drive(s, ctx, body), {"threshold": 250000})


async def new_payee_intl(s: AsyncSession, p: dict) -> dict:
    """#7: a brand-new payee and a large international wire (call-back required above the company threshold)."""
    ctx = await base._ctx(s, p, "treasurer2")
    debit = await base._debit(s, ctx, D(1_000_000))
    cands = await _wire_payees(s, ctx, True)

    def build(payee, acct):  # noqa: ANN001, ANN202
        payee.created_at, payee.last_paid_at = utcnow(), None  # the payee is new to the company
        return {"rail": "wire_intl", "payment_type": "usd_wire", "payment_subtype": "mt103_pacs008", "debit_account_id": debit.id, "payee_id": payee.id, "amount": str(p.get("amount", 480000)), "currency": "USD", "charges": "SHA", "purpose_code": "GDDS",
                "remittance_text": "Equipment purchase"}
    pm, payee = await _try(s, ctx, cands, build)
    return base._out(pm, {"payee": payee.name})


async def fx_anomaly(s: AsyncSession, p: dict) -> dict:
    """#8: a currency the company has never used."""
    ctx = await base._ctx(s, p, "treasurer2")
    debit = await base._debit(s, ctx, D(1_000_000))
    stats = await engine.company_stats(s, ctx.company_id)
    cands = await _wire_payees(s, ctx, True)
    scored = []
    for payee, acct in cands:
        ccy = acct.currency
        if ccy and ccy != "USD":
            scored.append((0 if ccy not in stats["currencies"] else 1, payee, acct))
    scored.sort(key=lambda x: x[0])
    ordered = [(py, ac) for _o, py, ac in scored] or cands

    def build(payee, acct):  # noqa: ANN001, ANN202
        ccy = acct.currency if acct and acct.currency not in (None, "USD") else "EUR"
        local = rates.convert(D(str(p.get("usd", 300000))), "USD", ccy)
        return {"rail": "wire_intl", "payment_type": "fx_wire", "payment_subtype": "spot", "debit_account_id": debit.id, "payee_id": payee.id, "amount": str(local.quantize(D("1"))), "currency": ccy, "charges": "SHA", "purpose_code": "GDDS",
                "remittance_text": "Supplier payment"}
    pm, payee = await _try(s, ctx, ordered, build)
    return base._out(pm, {"payee": payee.name, "currency": pm.currency})


async def login_takeover(s: AsyncSession, p: dict) -> dict:
    """#10: after-hours sign-in from a new device in a new country, then a payee bank-detail edit. Login and payee change are each scored (FRD-01)."""
    ctx = await base._ctx(s, p, p.get("user", "treasurer1"))
    user = await s.get(User, ctx.user_id)
    geo = {"country": "NG", "city": "Lagos", "lat": 6.52, "lon": 3.38, "bad_reputation": True}
    dev = Device(id=uuid7(), user_id=user.id, fingerprint_hash=security.sha256(f"scn-{uuid7()}"), label="Chrome on Linux", info_json={"browser": "Chrome", "os": "Linux"}, trusted=False)
    s.add(dev)
    await s.flush()
    sess = UserSession(id=uuid7(), user_id=user.id, device_id=dev.id, ip="41.58.12.9", geo_json=geo, last_seen_at=utcnow(), mfa_passed=True, risk_score=650, refresh_hash=security.sha256(uuid7()), active_company_id=user.company_id)
    s.add(sess)
    s.add(LoginEvent(id=uuid7(), at=utcnow(), user_id=user.id, company_id=user.company_id, login_id=user.login_id, outcome="success", ip="41.58.12.9", user_agent="scenario", device_id=dev.id, geo_json=geo, new_device=True))
    login_ra = await engine.score_event(s, user.company_id, "login", user.id, 0, [
        {"rule": "new_device", "name": "New device", "points": 200, "reason": "First sign-in from this device.", "client_visible": True, "detail": {}, "action": "score"},
        {"rule": "new_country", "name": "New country", "points": 300, "reason": "First sign-in from Nigeria; the last one was in the United States.", "client_visible": True, "detail": {}, "action": "score"},
        {"rule": "bad_ip", "name": "IP reputation", "points": 100, "reason": "The address has a poor reputation.", "client_visible": False, "detail": {}, "action": "score"},
        {"rule": "after_hours", "name": "After hours", "points": 50, "reason": "Signed in at 03:12 local time.", "client_visible": True, "detail": {}, "action": "score"}])
    await alerts.emit(s, "sec.new_device", user.company_id, user_id=user.id, title="New device sign-in from Lagos, Nigeria", body="If this was not you, call us now.", severity="critical")
    # then the payee edit from that risky session
    ctx.session_risk, ctx.device_id = 650, dev.id
    payee = next((x for x in (await s.scalars(select(Payee).where(Payee.company_id == ctx.company_id, Payee.status == "active").order_by(func.random()).limit(30))).all() if not x.pending_change_json), None)
    if payee is None:
        raise AppError("NOT_FOUND", "No payee without a pending change to edit.")
    acct = await s.scalar(select(PayeeAccount).where(PayeeAccount.payee_id == payee.id, PayeeAccount.active.is_(True)))
    res = await payees.request_edit(s, ctx, payee, {"accounts": [{"id": acct.id, "account_number": f"8{uuid7().replace('-', '')[:9]}"}]})
    payee_ra = await engine.score_event(s, ctx.company_id, "payee_change", payee.id, 0, [
        {"rule": "payee_edit_risky_session", "name": "Payee edit from a risky session", "points": 380, "reason": f"{payee.name}'s bank account was changed from a session that has a high risk score.", "client_visible": True, "detail": {"session_risk": 650}, "action": "score"},
        {"rule": "new_device_geo", "name": "New device and country", "points": 250, "reason": "The session is on a new device in a new country.", "client_visible": True, "detail": {}, "action": "score"}])
    case = await cases.open_case(s, ctx.company_id, "account_takeover", "scenario", f"After-hours sign-in as {user.display_name} from Lagos on a new device, then a bank-detail change for {payee.name}.", "critical",
                                 [("user", user.id), ("payee", payee.id)], scenario="login_takeover", callback=True)
    s.add(FraudCaseLink(case_id=case.id, object_type="session", object_id=sess.id)) if False else None
    await alerts.emit(s, "pay.held_fraud", ctx.company_id, title=f"Security review: change to payee {payee.name}", body="The bank is checking this change with you.", link=f"/fraud/cases/{case.id}", severity="critical")
    return {"user": user.login_id, "login_score": login_ra.score, "payee_change_score": payee_ra.score, "payee": payee.name, "edit": res["status"], "case": case.case_number, "outcome": payee_ra.outcome}


register_scenario("fraud_duplicate_wire", "Fraud", "Duplicate wire: same payee and amount twice", duplicate_wire)
register_scenario("fraud_velocity", "Fraud", "Velocity spike: many payments in minutes", velocity_spike)
register_scenario("fraud_structuring", "Fraud", "Structuring: amount just under a threshold to a new beneficiary", structuring)
register_scenario("fraud_new_payee_intl", "Fraud", "New payee and a large international wire (call-back)", new_payee_intl)
register_scenario("fraud_fx_anomaly", "Fraud", "FX anomaly: a currency this client never uses", fx_anomaly)
register_scenario("fraud_login_takeover", "Fraud", "After-hours login from a new device and country, then a payee edit", login_takeover)
_ = (timedelta, Payment, pay)
