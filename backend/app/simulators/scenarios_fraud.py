"""Control-panel fraud scenarios (SPEC 10.1): BEC bank-detail change, account takeover, mule beneficiary, sanctions hit.
Each builds a real payment through the payment service as a Northwind user, fast-tracks approval, and lets the pipeline's fraud/sanctions screening decide."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.clock import clock
from app.core.deps import build_ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.payments import service as pay
from app.domain.payments import statemachine as sm
from app.models.accounts import Account, AccountBalance
from app.models.fraud import WatchlistAccount
from app.models.identity import Company, User
from app.models.ops import ApprovalRequest
from app.models.payments import Payee, PayeeAccount, Payment
from app.simulators.control import register_scenario


async def _ctx(s: AsyncSession, p: dict, login: str = "treasurer1"):  # noqa: ANN202
    co = await s.scalar(select(Company).where(Company.short_code == p.get("company", "northwind")))
    u = await s.scalar(select(User).where(User.company_id == co.id, User.login_id == login))
    return await build_ctx(s, u.id, co.id)


async def _debit(s: AsyncSession, ctx, need: Decimal) -> Account:  # noqa: ANN001
    a = (await s.scalars(select(Account).join(AccountBalance, AccountBalance.account_id == Account.id).where(Account.company_id == ctx.company_id, Account.status == "open", Account.currency == "USD",
                                                                                                                Account.account_subtype.in_(("operating", "concentration_master", "disbursement")))
                         .order_by(AccountBalance.current_available.desc()).limit(1))).first()
    if a is None:
        raise AppError("NOT_FOUND", "No funded USD account.")
    return a


async def _drive(s: AsyncSession, ctx, body: dict, behaviour: dict | None = None) -> Payment:  # noqa: ANN001
    """Create, submit, fast-track approval and run the pipeline up to screening/transmission."""
    p, _ = await pay.create(s, ctx, body)
    if behaviour:
        p.behaviour_json = {**(p.behaviour_json or {}), **behaviour}
    await pay.submit(s, ctx, p, None, "scenario")
    req = await s.scalar(select(ApprovalRequest).where(ApprovalRequest.object_id == p.id, ApprovalRequest.object_type == "payment", ApprovalRequest.status == "pending"))
    if req is not None:
        req.status = "approved"
        req.current_level = len(req.levels_json)
        p.approvals_done, p.approved_at = p.approvals_required, utcnow()
        await sm.transition(s, p, "APPROVED", "scenario", "Approved (simulation)", {"request": req.id}, ctx=ctx)
        await pay.proceed(s, p, ctx)
    return p


def _out(p: Payment, extra: dict | None = None) -> dict:
    return {"payment_id": p.id, "reference": p.reference, "status": p.status, "hold_type": p.hold_type, "score": p.risk_score, "band": p.risk_band, "amount": format(p.amount, "f"),
            "factors": [f["reason"] for f in sorted(p.risk_factors_json or [], key=lambda f: -f.get("points", 0))[:3]], **(extra or {})}


async def bec_bank_change(s: AsyncSession, p: dict) -> dict:
    """Demo scenario 2: a trusted vendor's bank details were changed two days ago, then a large payment arrives."""
    ctx = await _ctx(s, p)
    cands = (await s.scalars(select(Payee).where(Payee.company_id == ctx.company_id, Payee.status == "active", Payee.screening_status == "clear", Payee.last_paid_at.is_not(None))
                             .order_by(func.random()).limit(40))).all()
    debit = await _debit(s, ctx, Decimal(250000))
    amount = Decimal(p.get("amount", 187500))
    last: Exception | None = None
    for payee in cands:
        if "demo" in (payee.tags_json or []) or (payee.verification_json or {}).get("result") != "match":
            continue
        acct = await s.scalar(select(PayeeAccount).where(PayeeAccount.payee_id == payee.id, PayeeAccount.active.is_(True)))
        if acct is None:
            continue
        rail = "wire_domestic" if "wire_domestic" in (acct.rail_set or []) else "ach_credit" if "ach_credit" in (acct.rail_set or []) else None
        if rail is None:
            continue
        try:
            async with s.begin_nested():
                acct.updated_at = utcnow() - timedelta(days=2)
                acct.account_number_enc = security.encrypt(f"9{uuid7().replace('-', '')[:9]}")
                acct.last4 = security.decrypt(acct.account_number_enc)[-4:]
                payee.cool_off_until = utcnow() - timedelta(days=1)
                body = {"rail": rail, "payment_type": "customer_transfer" if rail == "wire_domestic" else "vendor_payment", "payment_subtype": "standard" if rail == "wire_domestic" else "ccd",
                        "debit_account_id": debit.id, "payee_id": payee.id, "amount": str(amount), "remittance_text": "Invoice settlement"}
                pm = await _drive(s, ctx, body)
            return _out(pm, {"payee": payee.name, "rail": rail})
        except AppError as e:
            last = e
            continue
    raise AppError("NOT_FOUND", f"No suitable payee for the scenario ({getattr(last, 'message', 'none found')}).")


async def account_takeover(s: AsyncSession, p: dict) -> dict:
    """High session risk (new device, far location), after-hours, large one-time beneficiary."""
    ctx = await _ctx(s, p, "treasurer2")
    ctx.session_risk = 640
    known = (await s.scalars(select(PayeeAccount).where(PayeeAccount.company_id == ctx.company_id, PayeeAccount.routing_number.is_not(None)).limit(1))).first()
    debit = await _debit(s, ctx, Decimal(500000))
    one_time = {"name": "Quick Settle Services", "type": "business", "routing_number": known.routing_number, "account_number": f"7{uuid7().replace('-', '')[:9]}", "bank_name": known.bank_name, "bank_country": "US"}
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "one_time_payee": one_time, "amount": str(p.get("amount", 240000)),
            "remittance_text": "Urgent"}
    pm = await _drive(s, ctx, body, {"form": {"seconds_on_form": 4, "paste_count": 5}})
    return _out(pm, {"session_risk": ctx.session_risk})


async def mule_payment(s: AsyncSession, p: dict) -> dict:
    """The beneficiary account is on the bank's mule list: blocked."""
    ctx = await _ctx(s, p)
    num = "000123456789"
    h = security.sha256(num)
    if not await s.scalar(select(WatchlistAccount.id).where(WatchlistAccount.account_number_hash == h)):
        s.add(WatchlistAccount(id=uuid7(), list_type="mule", account_number_hash=h, last4=num[-4:], name="Mule account (scenario)", note="Added by the fraud scenario"))
    known = (await s.scalars(select(PayeeAccount).where(PayeeAccount.company_id == ctx.company_id, PayeeAccount.routing_number.is_not(None)).limit(1))).first()
    debit = await _debit(s, ctx, Decimal(100000))
    one_time = {"name": "Evergreen Supplies Co", "type": "business", "routing_number": known.routing_number, "account_number": num, "bank_name": known.bank_name, "bank_country": "US"}
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "one_time_payee": one_time, "amount": str(p.get("amount", 48000)),
            "remittance_text": "Deposit"}
    return _out(await _drive(s, ctx, body))


async def sanctions_hit(s: AsyncSession, p: dict) -> dict:
    """The beneficiary name fuzzy-matches a sanctions list entry: held for compliance."""
    ctx = await _ctx(s, p)
    known = (await s.scalars(select(PayeeAccount).where(PayeeAccount.company_id == ctx.company_id, PayeeAccount.routing_number.is_not(None)).limit(1))).first()
    debit = await _debit(s, ctx, Decimal(100000))
    name = p.get("name", "Northern Meridian Trading L.L.C.")
    one_time = {"name": name, "type": "business", "routing_number": known.routing_number, "account_number": f"5{uuid7().replace('-', '')[:9]}", "bank_name": known.bank_name, "bank_country": "US"}
    body = {"rail": "wire_domestic", "payment_type": "customer_transfer", "payment_subtype": "standard", "debit_account_id": debit.id, "one_time_payee": one_time, "amount": str(p.get("amount", 31000)),
            "remittance_text": "Consulting"}
    return _out(await _drive(s, ctx, body), {"name": name})


register_scenario("fraud_bec", "Fraud", "BEC: payee bank details changed, then a large payment", bec_bank_change)
register_scenario("fraud_takeover", "Fraud", "Account takeover: risky session, rushed large wire to a new beneficiary", account_takeover)
register_scenario("fraud_mule", "Fraud", "Payment to a mule-listed beneficiary account (blocked)", mule_payment)
register_scenario("fraud_sanctions", "Fraud", "Beneficiary name matches a sanctions list entry", sanctions_hit)
_ = clock
