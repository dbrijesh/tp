"""Payment lifecycle: create, submit, approve, release, screening, validation, transmission, cancel, recall, reverse, repair, copy
(PAY-01, 07, 09, 10, 17..22; XFER-01..09; APPR; FRD hooks)."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.filestore import store
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.domain.approvals import service as approvals
from app.domain.payees import service as payees
from app.domain.payments import ledger, messages, rules, statemachine as sm
from app.entitlements import service as ents
from app.models.accounts import Account, AccountBalance, AccountGroupMember
from app.models.identity import Company, LegalEntity, User
from app.models.ops import ApprovalAction, ApprovalRequest, ApprovalRule, CheckIssue
from app.models.payments import ApprovedBank, BankDirectory, FxDeal, Payee, PayeeAccount, Payment, PaymentAddenda, PaymentBatch, PaymentEvent, PaymentTemplate
from app.simulators import payment_hub

SEC_CODES_OK = {"CCD", "CCD+", "CTX", "PPD", "PPD+", "IAT", "WEB", "TEL"}
CUTOFF_RAIL = {"ach_credit": "ach", "ach_debit": "ach"}


async def next_reference(s: AsyncSession) -> str:
    n = (await s.scalar(select(func.count()).select_from(Payment))) or 0
    return f"PAY-{clock.today().year}-{n + 1:06d}"


async def _account(s: AsyncSession, ctx: Ctx, account_id: str | None, what: str, allow_credit: bool = False, allow_external: bool = False) -> Account:
    if not account_id:
        raise AppError("VALIDATION_ERROR", f"Choose the {what} account.", {"fields": [{"field": f"{what}_account_id", "message": "Required"}]})
    a = await s.get(Account, account_id)
    if a is None or a.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", f"The {what} account was not found.")
    if a.status != "open":
        raise AppError("VALIDATION_ERROR", f"The {what} account is {a.status.replace('_', ' ')}.")
    if a.is_external and not allow_external:
        raise AppError("VALIDATION_ERROR", f"The {what} account is at another bank and cannot be used here.")
    if a.account_type == "credit" and not allow_credit:
        raise AppError("VALIDATION_ERROR", f"The {what} account is a credit account.")
    return a


async def _prepare(s: AsyncSession, ctx: Ctx, body: dict, existing: Payment | None = None) -> tuple[dict, list[dict], list[str]]:  # noqa: C901
    """Validate and compute every column for a payment. Returns (columns, addenda rows, warnings)."""
    warns: list[str] = []
    rail, ptype, sub = body["rail"], body["payment_type"], body.get("payment_subtype")
    node = rules.tree_node(rail, ptype, sub)
    perm = f"{node['permission']}.initiate"
    is_loan_draw = rail == "book" and ptype == "loan" and sub == "drawdown"
    debit = await _account(s, ctx, body.get("debit_account_id"), "debit", allow_credit=is_loan_draw)
    ctx.need(perm, debit.id)
    try:
        amount = Decimal(str(body.get("amount")))
    except Exception as e:  # noqa: BLE001
        raise AppError("VALIDATION_ERROR", "Enter the amount as a number.", {"fields": [{"field": "amount", "message": "Not a number"}]}) from e
    is_prenote = bool(node.get("prenote") or body.get("is_prenote"))
    if is_prenote:
        amount = Decimal(0)
    elif amount <= 0:
        raise AppError("VALIDATION_ERROR", "The amount must be greater than zero.", {"fields": [{"field": "amount", "message": "Must be greater than zero"}]})
    ccy = (body.get("currency") or debit.currency).upper()
    if ccy not in R.CURRENCIES:
        raise AppError("VALIDATION_ERROR", f"{ccy} is not a supported payment currency.")
    amount = rules.quantize(amount, ccy)
    same_day = bool(body.get("same_day_ach")) and rail in ("ach_credit", "ach_debit")
    col: dict[str, Any] = dict(rail=rail, payment_type=ptype, payment_subtype=sub, sec_code=node.get("sec"), addenda_type=node.get("addenda"), is_prenote=is_prenote, same_day_ach=same_day,
                              is_b2c=bool(node.get("b2c")), international=bool(node.get("international")) or rail == "wire_intl", dc=node.get("dc", "C"), currency=ccy, amount=amount,
                              debit_account_id=debit.id, purpose_code=body.get("purpose_code"), remittance_text=(body.get("remittance_text") or "")[:400] or None,
                              customer_reference=(body.get("customer_reference") or "")[:40] or None, charges=body.get("charges"), attachments_json=body.get("attachments") or [],
                              entry_mode=body.get("entry_mode") or "single", template_id=body.get("template_id"), ach_entry_desc=(body.get("ach_entry_desc") or "")[:10] or None)
    # ---- counterparty
    payee = acct = None
    snapshot: dict | None = None
    if rail == "book":
        credit = await _account(s, ctx, body.get("credit_account_id"), "credit", allow_credit=ptype in ("loan", "card"), allow_external=False) if (ptype != "book_transfer") else None
        if ptype in ("internal_transfer", "loan", "card"):
            if is_loan_draw:  # drawdown: source is the revolver account, target is a deposit account
                if credit is None or credit.account_type == "credit":
                    raise AppError("VALIDATION_ERROR", "Choose the deposit account to receive the drawdown.")
                ctx.need("transfers.loan.initiate", credit.id)
            elif credit.id == debit.id:
                raise AppError("VALIDATION_ERROR", "The debit and credit accounts must be different.")
            col["credit_account_id"] = credit.id
            col["payee_name"] = credit.nickname or f"••••{credit.account_number_last4}"
            if ptype == "loan" and not is_loan_draw and credit.account_type != "credit":
                raise AppError("VALIDATION_ERROR", "A loan payment must go to a loan account.")
            col["country"] = credit.country
            if credit.currency != debit.currency and sub != "cross_currency" and ptype == "internal_transfer":
                raise AppError("VALIDATION_ERROR", "The accounts are in different currencies. Choose the cross-currency option to get an FX quote.")
            ccy = credit.currency if ptype == "internal_transfer" else ccy
            col["currency"] = ccy
            col["amount"] = amount = rules.quantize(amount, ccy)
        else:  # book transfer to another Demo Bank client: payee on the approved list with a Demo Bank account
            if not body.get("payee_id"):
                raise AppError("VALIDATION_ERROR", "Choose an approved payee for a book transfer to another Demo Bank client.")
            payee, acct = await payees.usable(s, ctx, body["payee_id"], "book", body.get("payee_account_id"))
            if (acct.routing_number or "") != messages.DEMO_ABA:
                raise AppError("VALIDATION_ERROR", "This payee does not have a Demo Bank account. Use ACH or a wire instead.")
            snapshot = await rules.beneficiary_snapshot(s, payee, acct, None)
            col.update(payee_id=payee.id, payee_account_id=acct.id, payee_name=payee.name, country=payee.country)
    elif rail == "card":
        col["payee_name"] = body.get("payee_name") or "Supplier"
        col["country"] = "US"
    else:
        if body.get("payee_id"):
            payee, acct = await payees.usable(s, ctx, body["payee_id"], rail, body.get("payee_account_id"))
            snapshot = await rules.beneficiary_snapshot(s, payee, acct, None)
            col.update(payee_id=payee.id, payee_account_id=acct.id)
        elif body.get("one_time_payee"):
            ctx.need("payees.onetime")
            ot = body["one_time_payee"]
            probs = payees.validate_account({**ot, "bank_country": ot.get("bank_country") or ot.get("country") or "US"})
            if probs or not ot.get("name"):
                raise AppError("VALIDATION_ERROR", (probs or ["Enter the beneficiary name."])[0], {"fields": [{"field": "one_time_payee", "message": m} for m in probs]})
            snapshot = await rules.beneficiary_snapshot(s, None, None, ot)
            warns.append("One-time payee: this is a new beneficiary and carries extra fraud risk. Save them as a payee for repeat payments.")
        else:
            raise AppError("VALIDATION_ERROR", "Choose a payee.", {"fields": [{"field": "payee_id", "message": "Required"}]})
        bt = snapshot.get("type", "business")
        from app.sam import admin as sam_admin
        for ident in (snapshot.get("routing_number"), snapshot.get("bic")):  # FOPS-39: a bank the directory no longer lists cannot receive new payments
            if ident:
                await sam_admin.assert_bank_allowed(s, ident)
        if rail in ("ach_credit", "ach_debit"):
            if node.get("b2c") and bt == "business":
                raise AppError("VALIDATION_ERROR", f"{snapshot['name']} is a business payee. Use a corporate payment type (CCD/CTX) instead of {node['sec']}.")
            if not node.get("b2c") and bt == "consumer" and node.get("sec") in ("CCD", "CCD+", "CTX"):
                raise AppError("VALIDATION_ERROR", f"{snapshot['name']} is a consumer payee. Use a consumer payment type (PPD/WEB/TEL) instead of {node['sec']}.")
            if not snapshot.get("routing_number"):
                raise AppError("VALIDATION_ERROR", "ACH needs the payee's 9-digit ABA routing number.")
        if rail == "wire_domestic" and not snapshot.get("routing_number") and not snapshot.get("bic"):
            raise AppError("VALIDATION_ERROR", "A domestic wire needs the payee bank's ABA routing number.")
        if rail == "instant":
            net = node.get("network", "RTP")
            lim = rules.NETWORK_LIMITS[net]
            if rules.base_amount(amount, ccy) > lim:
                raise AppError("LIMIT_EXCEEDED", f"{net} payments are limited to {lim:,.0f} per payment. Use a wire for this amount.", {"limit": str(lim), "network": net})
            if ccy != "USD":
                raise AppError("VALIDATION_ERROR", "Instant payments are in USD only.")
            if snapshot.get("routing_number"):
                bd = await s.scalar(select(BankDirectory).where(BankDirectory.identifier == snapshot["routing_number"], BankDirectory.type == "aba"))
                if bd and not (bd.rtp_participant if net == "RTP" else bd.fednow_participant):
                    warns.append(f"{snapshot.get('bank_name') or 'The beneficiary bank'} may not take {net} payments. The network will reject if it does not.")
        if rail == "wire_intl":
            cc = (snapshot.get("bank_country") or snapshot.get("country") or "").upper()
            col["country"] = cc
            if cc == "US":
                raise AppError("VALIDATION_ERROR", "This beneficiary bank is in the US. Use a domestic wire instead.")
            if cc in rules.HIGH_RISK and cc in ("KP", "IR", "SY", "CU"):
                warns.append(f"{cc} is an embargoed destination. The payment will be held for compliance review.")
            if cc in rules.PURPOSE_REQUIRED and not body.get("purpose_code"):
                raise AppError("VALIDATION_ERROR", f"Payments to {cc} need a purpose code.", {"fields": [{"field": "purpose_code", "message": "Required for this country"}]})
            if not col["charges"]:
                col["charges"] = "SHA"
            if col["charges"] not in ("OUR", "SHA", "BEN"):
                raise AppError("VALIDATION_ERROR", "Charges must be OUR, SHA or BEN.")
            if not (snapshot.get("iban") or snapshot.get("account_number_enc")):
                raise AppError("VALIDATION_ERROR", "The beneficiary needs an IBAN or account number.")
        else:
            col["country"] = (snapshot.get("country") or "US").upper()
        col["payee_name"] = snapshot["name"]
    # ---- NOTE-20: optional intermediary bank for a wire (BIC or ABA, name, account at the intermediary). Kept on the payment so a saved payee's own details are not changed.
    inter = body["intermediary"] if "intermediary" in body else ((existing.behaviour_json or {}).get("intermediary") if existing else None)
    if inter:
        if rail not in ("wire_domestic", "wire_intl"):
            raise AppError("VALIDATION_ERROR", "An intermediary bank can only be added to a wire.")
        bic, aba = (inter.get("bic") or "").strip().upper(), (inter.get("aba") or "").strip()
        if not bic and not aba:
            raise AppError("VALIDATION_ERROR", "Enter the intermediary bank's SWIFT BIC or ABA routing number.", {"fields": [{"field": "intermediary", "message": "BIC or ABA needed"}]})
        if bic and not re.fullmatch(r"[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?", bic):
            raise AppError("VALIDATION_ERROR", "The intermediary BIC must be 8 or 11 letters and digits, for example CHASUS33.", {"fields": [{"field": "intermediary", "message": "Invalid BIC"}]})
        if aba and not re.fullmatch(r"\d{9}", aba):
            raise AppError("VALIDATION_ERROR", "The intermediary ABA routing number must be 9 digits.", {"fields": [{"field": "intermediary", "message": "Invalid ABA"}]})
        inter = {"bic": bic or None, "aba": aba or None, "name": (inter.get("name") or "").strip()[:35] or None, "account": (inter.get("account") or "").strip()[:34] or None}
        snapshot = {**snapshot, "intermediary_bic": bic or snapshot.get("intermediary_bic"), "intermediary_aba": aba or None, "intermediary_name": inter["name"], "intermediary_account": inter["account"]}
    beh = {**((existing.behaviour_json or {}) if existing else {})}
    if inter:
        beh["intermediary"] = inter
    else:
        beh.pop("intermediary", None)
    col["behaviour_json"] = beh
    col["one_time_payee_json"] = snapshot
    # ---- addenda (tax, child support, CTX)
    addenda: list[dict] = []
    ad = body.get("addenda") or {}
    if node.get("addenda") == "TXP":
        for k in ("taxpayer_id", "tax_type_code", "period_end"):
            if not ad.get(k):
                raise AppError("VALIDATION_ERROR", f"Tax payments need {k.replace('_', ' ')}.", {"fields": [{"field": f"addenda.{k}", "message": "Required"}]})
        amts = ad.get("amounts") or [{"type": "1", "amount": str(amount)}]
        if sum(Decimal(str(a["amount"])) for a in amts) != amount:
            raise AppError("VALIDATION_ERROR", "The tax amounts by sub-category must add up to the payment amount.")
        addenda.append({"type": "TXP", "fields": {**ad, "amounts": amts}})
    elif node.get("addenda") == "DED":
        for k in ("case_id", "employee_name", "pay_date", "fips_code"):
            if not ad.get(k):
                raise AppError("VALIDATION_ERROR", f"Child support payments need {k.replace('_', ' ')}.", {"fields": [{"field": f"addenda.{k}", "message": "Required"}]})
        addenda.append({"type": "DED", "fields": {**ad, "ssn": ad.get("ssn") or "XXXXXXXXX"}})
    elif node.get("addenda") == "EDI820":
        inv = ad.get("invoices") or []
        if not inv:
            raise AppError("VALIDATION_ERROR", "CTX payments need at least one invoice line (invoice number and amount).")
        addenda.append({"type": "CTX", "fields": ad})
    elif node.get("addenda") == "remittance" and (body.get("remittance_text") or ad.get("text")):
        addenda.append({"type": "PPD+", "fields": {"text": ad.get("text") or body.get("remittance_text")}})
    # ---- FX
    fx = await rules.resolve_fx(s, ctx, col["currency"], debit.currency, amount, body.get("fx_quote_id"), body.get("fx_deal_id"), lock=False)
    col.update(debit_amount=fx["debit_amount"], debit_currency=fx["debit_currency"], fx_rate=fx["rate"], fx_deal_id=fx["deal_id"])
    if fx["fx"] and not ctx.has("fx.quote") and rail != "book":
        raise AppError("FORBIDDEN", "You need FX quote permission to pay in a different currency.")
    col["base_amount"] = rules.base_amount(amount, col["currency"])
    # ---- dates & cut-offs (XFER-09)
    want = date.fromisoformat(body["value_date"]) if body.get("value_date") else None
    today = clock.today()
    earliest = rules.earliest_effective(rail, same_day, col["currency"])
    e_date = date.fromisoformat(earliest["date"])
    if want is None:
        want = e_date
    if want < today:
        raise AppError("VALIDATION_ERROR", "The value date cannot be in the past.", {"fields": [{"field": "value_date", "message": "In the past"}]})
    if want > today + timedelta(days=365):
        raise AppError("VALIDATION_ERROR", "Payments can be dated at most one year ahead.")
    eff = calendars.effective_date_for(rail_cutoff(rail, same_day), want, product="fx" if (rail == "wire_intl" and fx["fx"]) else "*", currency=col["currency"])
    col["value_date"] = want.isoformat()
    col["effective_date"] = eff["effective_date"] if rail not in ("instant",) else want.isoformat()
    if eff["adjusted"] and eff["reason"]:
        col["cutoff_note"] = eff["reason"]
        warns.append(eff["reason"])
    # ---- fees
    fee = await rules.fee_for(s, ctx, rail, sub, same_day, fx["fx"])
    col["fee_amount"] = Decimal(fee["amount"])
    col["fees_json"] = fee
    return col, addenda, warns


def rail_cutoff(rail: str, same_day: bool) -> str:
    return rules.rail_key(rail, same_day)


def _facts(p: Payment, debit: Account | None, group_ids: list[str], new_payee: bool) -> dict:
    return {"rail": p.rail, "payment_type": p.payment_type, "payment_subtype": p.payment_subtype, "currency": p.currency, "amount": p.amount, "base_amount": p.base_amount,
            "debit_account_id": p.debit_account_id, "group_ids": group_ids, "new_payee": new_payee, "country": p.country, "from_template": p.entry_mode in ("template", "template_group", "recurring"),
            "initiator_id": p.created_by, "entry_mode": p.entry_mode}


async def create(s: AsyncSession, ctx: Ctx, body: dict, batch_id: str | None = None) -> tuple[Payment, list[str]]:
    from app.hierarchy.service import assert_can_pay  # SAM-182: a dormant or closed node cannot start new payments

    await assert_can_pay(s, ctx.company_id)
    col, addenda, warns = await _prepare(s, ctx, body)
    col.pop("cutoff_note", None)
    dups = await rules.find_duplicates(s, ctx, col.get("payee_id"), col.get("payee_name"), col["amount"], col["currency"], col["value_date"])
    if dups:
        warns.append(f"Possible duplicate: {dups[0].reference} to the same payee for the same amount on {dups[0].value_date}. You will need a reason to submit this one.")
    p = Payment(id=uuid7(), company_id=ctx.company_id, reference=await next_reference(s), status="DRAFT", direction="OUT", created_by=ctx.user_id, batch_id=batch_id, e2e_id=None,
                duplicate_override_reason=body.get("duplicate_override_reason"), **{**col, "behaviour_json": {**(body.get("behaviour") or {}), **col.get("behaviour_json", {})}})
    p.e2e_id = p.reference
    s.add(p)
    await s.flush()
    for a in addenda:
        s.add(PaymentAddenda(payment_id=p.id, type=a["type"], fields_json=a["fields"]))
    s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=utcnow(), from_status=None, to_status="DRAFT", actor=ctx.user.display_name, reason="Created",
                       payload_json={"entry_mode": p.entry_mode}))
    await audit(s, ctx, "payment.created", "payment", p.id, after={"reference": p.reference, "rail": p.rail, "type": p.payment_type, "amount": str(p.amount), "currency": p.currency, "payee": p.payee_name})
    return p, warns


async def update_draft(s: AsyncSession, ctx: Ctx, p: Payment, body: dict) -> tuple[Payment, list[str]]:
    if p.status not in ("DRAFT", "FORMAT_REJECTED", "REJECTED_BY_APPROVER", "EXPIRED"):
        raise AppError("INVALID_TRANSITION", "Only drafts and rejected items can be edited.")
    merged = {"rail": p.rail, "payment_type": p.payment_type, "payment_subtype": p.payment_subtype, "debit_account_id": p.debit_account_id, "credit_account_id": p.credit_account_id,
              "payee_id": p.payee_id, "payee_account_id": p.payee_account_id, "amount": str(p.amount), "currency": p.currency, "value_date": p.value_date, "purpose_code": p.purpose_code,
              "remittance_text": p.remittance_text, "customer_reference": p.customer_reference, "charges": p.charges, "same_day_ach": p.same_day_ach, "entry_mode": p.entry_mode,
              "template_id": p.template_id, "attachments": p.attachments_json, "is_prenote": p.is_prenote}
    if not p.payee_id and p.rail not in ("book", "card"):
        merged["one_time_payee"] = _unsnap(p.one_time_payee_json)
    ad = await s.scalar(select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))
    if ad:
        merged["addenda"] = ad.fields_json
    merged.update({k: v for k, v in body.items() if v is not None or k in ("payee_id",)})
    col, addenda, warns = await _prepare(s, ctx, merged, p)
    col.pop("cutoff_note", None)
    before = {"amount": str(p.amount), "payee": p.payee_name}
    for k, v in col.items():
        setattr(p, k, v)
    for old in (await s.scalars(select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))).all():
        await s.delete(old)
    for a in addenda:
        s.add(PaymentAddenda(payment_id=p.id, type=a["type"], fields_json=a["fields"]))
    p.version += 1
    await audit(s, ctx, "payment.edited", "payment", p.id, before=before, after={"amount": str(p.amount), "payee": p.payee_name})
    return p, warns


def _unsnap(b: dict | None) -> dict:
    if not b:
        return {}
    out = dict(b)
    if out.get("account_number_enc"):
        from app.core import security

        out["account_number"] = security.decrypt(out.pop("account_number_enc"))
    return out


# ---- submit / approval -----------------------------------------------------------------------------------------------------------
async def _limits(s: AsyncSession, ctx: Ctx, p: Payment, stage: str, user_id: str | None = None) -> None:
    await ents.check_limits(s, p.company_id, user_id or p.created_by, rules.rail_key(p), p.sec_code, "USD", p.debit_account_id, p.base_amount or Decimal(0), stage)


async def submit(s: AsyncSession, ctx: Ctx, p: Payment, request: Any = None, override_reason: str | None = None) -> Payment:
    if p.status not in ("DRAFT", "EXPIRED", "FORMAT_REJECTED"):
        raise AppError("INVALID_TRANSITION", "This payment cannot be submitted from its current status.")
    if p.created_by != ctx.user_id and not ctx.has("payments.admin"):
        raise AppError("FORBIDDEN", "Only the person who created a draft can submit it.")
    # re-run the full validation at submission (payee/bank may have changed, accounts may be frozen)
    body = {"rail": p.rail, "payment_type": p.payment_type, "payment_subtype": p.payment_subtype, "debit_account_id": p.debit_account_id, "credit_account_id": p.credit_account_id, "payee_id": p.payee_id,
            "payee_account_id": p.payee_account_id, "amount": str(p.amount), "currency": p.currency, "value_date": p.value_date, "purpose_code": p.purpose_code, "remittance_text": p.remittance_text,
            "customer_reference": p.customer_reference, "charges": p.charges, "same_day_ach": p.same_day_ach, "entry_mode": p.entry_mode, "template_id": p.template_id, "is_prenote": p.is_prenote,
            "fx_deal_id": p.fx_deal_id}
    if not p.payee_id and p.rail not in ("book", "card"):
        body["one_time_payee"] = _unsnap(p.one_time_payee_json)
    ad = await s.scalar(select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))
    if ad:
        body["addenda"] = ad.fields_json
    keep_snapshot = p.one_time_payee_json if (p.status == "FORMAT_REJECTED" or (p.behaviour_json or {}).get("format_repaired")) else None
    col, _addenda, _w = await _prepare(s, ctx, body, p)
    cn = col.pop("cutoff_note", None)
    if cn and p.value_date == clock.today().isoformat() and not (p.behaviour_json or {}).get("accept_next_day") and p.rail != "instant":
        raise AppError("CUTOFF_PASSED", cn, {"earliest": rules.earliest_effective(p.rail, p.same_day_ach, p.currency)["date"]})
    for k, v in col.items():
        if k == "one_time_payee_json" and keep_snapshot is not None:
            continue
        setattr(p, k, v)
    # duplicate detection needs a reason (PAY-17)
    dups = await rules.find_duplicates(s, ctx, p.payee_id, p.payee_name, p.amount, p.currency, p.value_date, exclude_id=p.id)
    reason = override_reason or p.duplicate_override_reason
    if dups and not reason:
        raise AppError("DUPLICATE_PAYMENT", f"{dups[0].reference} to the same payee for the same amount is already on {dups[0].value_date}. Give a reason to continue.", {"duplicate": dups[0].reference})
    if dups:
        p.duplicate_override_reason = reason
    # funds / limits at initiation (6.3)
    await _limits(s, ctx, p, "initiate")
    # fraud scoring at initiation (FRD-01): step-up MFA band raises the challenge; hold/block are enforced at screening
    risk = await _score(s, ctx, p, "initiate")
    if risk and risk["outcome"] == "step_up" and request is not None:
        from app.auth import service as auth

        await auth.require_step_up(s, request, ctx, "payment_risk", {"score": risk["score"]})
    # lock FX at submission: a firm deal at the current rate (or the supplied deal)
    if p.currency != (p.debit_currency or p.currency):
        fx = await rules.resolve_fx(s, ctx, p.currency, p.debit_currency, p.amount, None, p.fx_deal_id, lock=True)
        p.debit_amount, p.fx_rate, p.fx_deal_id = fx["debit_amount"], fx["rate"], fx["deal_id"]
    debit = await s.get(Account, p.debit_account_id)
    grp = list((await s.scalars(select(AccountGroupMember.group_id).where(AccountGroupMember.account_id == p.debit_account_id))).all())
    new_payee = True
    if p.payee_id:
        payee = await s.get(Payee, p.payee_id)
        new_payee = payee.last_paid_at is None
    await sm.transition(s, p, "PENDING_APPROVAL", ctx.user.display_name, "Submitted", ctx=ctx)
    p.approved_at = None
    req = await approvals.create_request(s, ctx, "payment", p.id, _facts(p, debit, grp, new_payee), f"{p.reference}: {p.amount:,.2f} {p.currency} to {p.payee_name}", p.base_amount, "USD",
                                       auto=bool((p.behaviour_json or {}).get("control_no_approval")))
    rule = await s.get(ApprovalRule, req.rule_id) if req.rule_id else None
    p.approvals_required = sum(lv["k"] for lv in req.levels_json)
    p.approvals_done = 0
    p.behaviour_json = {**(p.behaviour_json or {}), "separate_release": bool(rule.separate_release) if rule else bool(ctx.setting("separate_release", False)), "approval_request_id": req.id,
                        "approval_rule": rule.name if rule else None}
    if p.risk_factors_json and not p.created_by:
        pass
    await s.flush()
    return p


async def _score(s: AsyncSession, ctx: Ctx | None, p: Payment, stage: str) -> dict | None:
    try:
        from app.domain.fraud import engine
    except ModuleNotFoundError:
        return None
    return await engine.score_payment(s, ctx, p, stage)


@approvals.on_approved("payment")
async def _payment_approved(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    p = await s.get(Payment, req.object_id)
    if p is None or p.status != "PENDING_APPROVAL":
        return
    p.approved_at = utcnow()
    p.approved_by = ctx.user_id if ctx else None
    p.approvals_done = p.approvals_required
    actor = ctx.user.display_name if ctx else "system"
    await sm.transition(s, p, "APPROVED", actor, "Fully approved", {"request": req.id}, ctx=ctx)
    try:
        await _limits(s, ctx, p, "approve", p.created_by)  # re-checked at approval (6.3)
    except AppError as e:
        await sm.transition(s, p, "CANCELLED", "system", f"Cancelled at approval: {e.message}")
        return
    if (p.behaviour_json or {}).get("separate_release") and p.entry_mode != "batch":
        await sm.transition(s, p, "PENDING_RELEASE", "system", "Waiting for release by a releaser", ctx=ctx)
        return
    await proceed(s, p, ctx)


@approvals.on_rejected("payment")
async def _payment_rejected(s: AsyncSession, req: ApprovalRequest, ctx: Ctx | None) -> None:
    p = await s.get(Payment, req.object_id)
    if p is None or p.status != "PENDING_APPROVAL":
        return
    last = (await s.execute(select(ApprovalAction).where(ApprovalAction.request_id == req.id).order_by(ApprovalAction.at.desc()))).scalars().first()
    await sm.transition(s, p, "REJECTED_BY_APPROVER", ctx.user.display_name if ctx else "approver", (last.reason if last else "Rejected"), ctx=ctx)


async def _approval_act_check(s: AsyncSession, ctx: Ctx, req: ApprovalRequest) -> None:
    """Approver needs the approve permission for this rail (and account) - APPR / SAM."""
    p = await s.get(Payment, req.object_id)
    if p is None:
        raise AppError("NOT_FOUND")
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    ctx.need(f"{node['permission']}.approve")


# ---- release / pipeline -----------------------------------------------------------------------------------------------------------
async def release(s: AsyncSession, ctx: Ctx, p: Payment, request: Any = None) -> Payment:
    if p.status != "PENDING_RELEASE":
        raise AppError("INVALID_TRANSITION", "Only approved payments waiting for release can be released.")
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    ctx.need(f"{node['permission']}.release")
    if request is not None and ctx.setting("step_up_threshold") is not None and float(p.base_amount or 0) >= float(ctx.setting("step_up_threshold", 10000)):
        from app.auth import service as auth

        await auth.require_step_up(s, request, ctx, "release_payment", {"reference": p.reference, "amount": str(p.amount)})
    await _limits(s, ctx, p, "release", p.created_by)
    await ach_exposure_check(s, ctx, p)
    p.released_by = ctx.user_id
    await audit(s, ctx, "payment.released", "payment", p.id, after={"reference": p.reference})
    await alerts.emit(s, "pay.released", p.company_id, title=f"Payment released: {p.reference} {p.amount:,.2f} {p.currency}", link=f"/payments/{p.id}", extra={"amount": p.amount}, dedupe_key=f"rel:{p.id}")
    await proceed(s, p, ctx)
    return p


async def ach_exposure_check(s: AsyncSession, ctx: Ctx | None, p: Payment) -> None:
    """PAY-21: company exposure across settlement days (credits: amount x days to settlement) checked at release."""
    if p.rail != "ach_credit":
        return
    company = await s.get(Company, p.company_id)
    limit = Decimal(str((company.settings_json or {}).get("ach_exposure_limit", 5_000_000)))
    cal = calendars.calendar_for("ach")
    today = clock.today()

    def exposure(amount: Decimal, eff: str) -> Decimal:
        days = max(1, calendars.business_days_between(cal, today, date.fromisoformat(eff)))
        return amount * days

    rows = (await s.scalars(select(Payment).where(Payment.company_id == p.company_id, Payment.rail == "ach_credit", Payment.id != p.id,
                                                  Payment.status.in_(("SCREENING", "VALIDATING", "AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "SCHEDULED", "ON_HOLD"))))).all()
    total = sum((exposure(r.base_amount or r.amount, r.effective_date or r.value_date) for r in rows), Decimal(0)) + exposure(p.base_amount or p.amount, p.effective_date or p.value_date)
    if total > limit:
        raise AppError("LIMIT_EXCEEDED", f"ACH exposure would be {total:,.0f}, over the company limit of {limit:,.0f}. Release fewer or smaller credits, or ask the bank to raise the limit.",
                       {"exposure": str(total), "limit": str(limit)})


async def proceed(s: AsyncSession, p: Payment, ctx: Ctx | None = None) -> Payment:
    """After approval/release: schedule if future-dated, otherwise screening -> validation -> transmission."""
    eff = date.fromisoformat(p.effective_date or p.value_date)
    if eff > clock.today() and p.rail != "instant":
        await sm.transition(s, p, "SCHEDULED", "system", f"Scheduled for {eff.isoformat()}", ctx=ctx)
        return p
    await consume(s, p)
    return await screen_and_send(s, p, ctx)


async def consume(s: AsyncSession, p: Payment) -> None:
    b = p.behaviour_json or {}
    if b.get("limits_consumed"):
        return
    await ents.consume_limits(s, p.company_id, p.created_by, rules.rail_key(p), p.sec_code, "USD", p.debit_account_id, p.base_amount or Decimal(0))
    p.behaviour_json = {**b, "limits_consumed": True}


async def screen_and_send(s: AsyncSession, p: Payment, ctx: Ctx | None = None) -> Payment:  # noqa: C901
    if p.status not in ("SCREENING",):
        await sm.transition(s, p, "SCREENING", "system", "Sanctions and fraud screening", ctx=ctx)
    debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
    bene = p.one_time_payee_json or {}
    # 1) cool-off (PAYEE-05)
    if p.payee_id:
        payee = await s.get(Payee, p.payee_id)
        if payee and payee.cool_off_until and payee.cool_off_until > utcnow():
            p.hold_type = "cool_off"
            return await sm.transition(s, p, "ON_HOLD", "system", f"Held: bank details for {payee.name} changed recently. The hold ends {payee.cool_off_until:%d %b %H:%M} UTC.", {"hold": "cool_off"}, ctx=ctx)
    # 2) sanctions (FRD-11); magic amount .66 forces a hit for demos
    parties = [(bene.get("name") or p.payee_name or "", "beneficiary"), (bene.get("bank_name") or "", "beneficiary bank"), (p.remittance_text or "", "remittance")]
    hits: list[dict] = []
    try:
        from app.domain.fraud import sanctions

        hits = await sanctions.screen_parties(s, p.company_id, "payment", p.id, [x for x in parties if x[0]], force=(p.amount * 100) % 100 == 66)
    except ModuleNotFoundError:
        if (p.amount * 100) % 100 == 66:
            hits = [{"name": bene.get("name"), "score": 99}]
    if hits:
        p.hold_type = "sanctions"
        return await sm.transition(s, p, "ON_HOLD", "system", "Held for a compliance review (potential sanctions match). No action is needed from you.", {"hold": "sanctions", "hits": len(hits)}, ctx=ctx)
    # 3) fraud scoring (FRD-01..05)
    risk = await _score(s, ctx, p, "screening")
    if risk:
        p.risk_score, p.risk_band, p.risk_factors_json = risk["score"], risk["band"], risk["factors"]
        if risk["outcome"] == "block":
            p.hold_type = "fraud"
            await sm.transition(s, p, "REJECTED_BY_BANK", "system", "Blocked by security controls. Contact the bank if this payment is genuine.", {"risk": risk["score"]}, ctx=ctx)
            try:
                from app.domain.fraud import cases

                await cases.open_for_hold(s, p, risk, ctx)  # blocked items get a case too, so analysts can review and the client can be contacted
            except ModuleNotFoundError:
                pass
            return p
        if risk["outcome"] == "hold" or risk.get("callback"):
            p.hold_type = "callback" if risk.get("callback") and risk["outcome"] != "hold" else "fraud"
            await sm.transition(s, p, "ON_HOLD", "system", risk["summary"], {"hold": p.hold_type, "risk": risk["score"], "factors": risk["factors"][:5]}, ctx=ctx)
            try:
                from app.domain.fraud import cases

                await cases.open_for_hold(s, p, risk, ctx)
            except ModuleNotFoundError:
                pass
            return p
    # 3b) very large wires wait for release by the bank (BO-05)
    company = await s.get(Company, p.company_id)
    if p.rail in ("wire_domestic", "wire_intl") and not (p.behaviour_json or {}).get("bank_released"):
        thr = Decimal(str((company.settings_json or {}).get("bank_release_threshold", 5_000_000)))
        if (p.base_amount or p.amount) >= thr:
            p.hold_type = "bank_release"
            return await sm.transition(s, p, "ON_HOLD", "system", f"Waiting for release by the bank: wires of {thr:,.0f} or more are released by an operator. No action is needed from you.", {"hold": "bank_release"}, ctx=ctx)
    # 4) pre-funding (PAY-22): hold for funds until the cut-off
    if debit is not None and p.rail in (company.settings_json or {}).get("prefunding_rails", []):
        bal = await s.get(AccountBalance, debit.id)
        need = (p.debit_amount or p.amount) + (p.fee_amount or 0)
        if bal is not None and bal.current_available + debit.overdraft_limit < need:
            p.hold_type = "funds"
            return await sm.transition(s, p, "ON_HOLD", "system", f"Held for funds: {debit.nickname or debit.account_number_last4} has {bal.current_available:,.2f} available but {need:,.2f} is needed. "
                                       "The payment sends automatically when funds arrive, until the cut-off.", {"hold": "funds"}, ctx=ctx)
    elif debit is not None and p.rail != "check":
        bal = await s.get(AccountBalance, debit.id)
        if bal is not None and bal.current_available + debit.overdraft_limit < (p.debit_amount or p.amount):
            await sm.transition(s, p, "REJECTED_BY_BANK", "system", "Insufficient funds in the debit account.", {"reject": "AM04"}, ctx=ctx)
            p.reject_code = "AM04"
            return p
    p.hold_type = None
    return await validate_and_transmit(s, p, ctx)


async def validate_and_transmit(s: AsyncSession, p: Payment, ctx: Ctx | None = None) -> Payment:
    if p.status not in ("VALIDATING",):
        await sm.transition(s, p, "VALIDATING", "system", "Checking the message format", ctx=ctx)
    debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
    le = await s.get(LegalEntity, debit.legal_entity_id) if debit else None
    msg = await messages.build(s, p, debit, le)
    if not msg.ok:
        p.format_error_json = {"errors": msg.errors[:20], "kind": msg.kind}
        first = msg.errors[0]
        await sm.transition(s, p, "FORMAT_REJECTED", "system", f"{first['field']}: {first['message']}", {"errors": msg.errors[:20]}, ctx=ctx)
        return p
    p.format_error_json = None
    if msg.kind != "none":
        key = store.put(f"outbound/{p.company_id}/{p.reference}.{msg.filename.rsplit('.', 1)[-1]}", msg.content)
        p.behaviour_json = {**(p.behaviour_json or {}), "message_key": key, "message_kind": msg.kind}
        if msg.extra.get("mt103"):
            store.put(f"outbound/{p.company_id}/{p.reference}.mt103", msg.extra["mt103"].encode())
        p.iso_message_id = msg.extra.get("msg_id") or p.iso_message_id
        p.uetr = msg.extra.get("uetr") or p.uetr
    await sm.transition(s, p, "AWAITING_TRANSMISSION", "system", "Message validated", ctx=ctx)
    return await transmit(s, p, ctx)


async def transmit(s: AsyncSession, p: Payment, ctx: Ctx | None = None) -> Payment:
    debit = await s.get(Account, p.debit_account_id) if p.debit_account_id else None
    now = clock.now()
    seq = (await s.scalar(select(func.count()).select_from(Payment).where(Payment.transmitted_at.is_not(None)))) or 0
    if p.rail in ("ach_credit", "ach_debit"):
        p.ach_batch_number = f"{(seq % 999) + 1:03d}"
        p.trace_number = f"{messages.DEMO_ABA[:8]}{(seq % 9_999_999) + 1:07d}"
    if p.rail == "wire_domestic":
        p.imad = f"{clock.today():%Y%m%d}MMQFMP{seq + 100000:06d}"
        p.omad = f"{clock.today():%Y%m%d}B1QDRC{seq + 200000:06d}"
    await sm.transition(s, p, "TRANSMITTED", "system", "Sent to the payment network", {"message": (p.behaviour_json or {}).get("message_kind")}, ctx=ctx)
    # funds leave the account when wires/instant/book are sent; ACH credits post at settlement (hub)
    if debit is not None and p.rail in ("wire_domestic", "wire_intl", "instant", "book"):
        await ledger.post_debit(s, p, debit)
        if p.rail == "book":
            await ledger.post_credit(s, p)
            await ledger.post_fee(s, p, debit)
    if p.fx_deal_id:
        d = await s.get(FxDeal, p.fx_deal_id)
        if d:
            d.utilised_amount += p.amount
            if d.utilised_amount >= d.buy_amount:
                d.status = "utilised"
    if p.payee_id:
        payee = await s.get(Payee, p.payee_id)
        if payee:
            payee.last_paid_at = utcnow()
    if p.rail == "book":  # book transfers settle instantly (XFER-08)
        await sm.transition(s, p, "COMPLETED", "system", "Posted to the ledger", ctx=ctx)
        return p
    if p.rail == "check":
        await _issue_check(s, p, debit)
        await sm.transition(s, p, "ACKNOWLEDGED", "system", "Check queued for printing", ctx=ctx)
        await sm.transition(s, p, "COMPLETED", "system", "Check issued and added to positive pay", ctx=ctx)
        return p
    if p.rail == "card":
        await sm.transition(s, p, "ACKNOWLEDGED", "system", "Virtual card created", ctx=ctx)
        await sm.transition(s, p, "COMPLETED", "system", "Virtual card number issued", ctx=ctx)
        return p
    await payment_hub.accept(s, p, sm)
    _ = now
    return p


async def _issue_check(s: AsyncSession, p: Payment, debit: Account | None) -> None:
    """PAY-20: checks issued through the portal auto-create positive pay issue records."""
    if debit is None:
        return
    n = (await s.scalar(select(func.max(cast(CheckIssue.check_number, Integer))).where(CheckIssue.account_id == debit.id))) or 50000
    num = str(int(n) + 1)
    s.add(CheckIssue(id=uuid7(), company_id=p.company_id, account_id=debit.id, check_number=num, amount=p.amount, issue_date=clock.today().isoformat(), payee_name=p.payee_name, source="portal",
                     payment_id=p.id, created_by=p.created_by))
    p.behaviour_json = {**(p.behaviour_json or {}), "check_number": num}


# ---- user actions -------------------------------------------------------------------------------------------------------------------
async def cancel(s: AsyncSession, ctx: Ctx, p: Payment, reason: str | None) -> Payment:
    cancellable = {"DRAFT", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "SCHEDULED", "ON_HOLD", "FORMAT_REJECTED"}
    if p.status not in cancellable:
        raise AppError("INVALID_TRANSITION", "A payment that has been sent to the network cannot be cancelled. Use recall instead.")
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    if p.created_by != ctx.user_id:
        ctx.need(f"{node['permission']}.cancel")
    if p.status == "PENDING_APPROVAL":
        req = await s.scalar(select(ApprovalRequest).where(ApprovalRequest.object_type == "payment", ApprovalRequest.object_id == p.id, ApprovalRequest.status == "pending"))
        if req:
            req.status = "cancelled"
    await sm.transition(s, p, "CANCELLED", ctx.user.display_name, reason or "Cancelled by user", ctx=ctx)
    return p


async def delete_draft(s: AsyncSession, ctx: Ctx, p: Payment) -> None:
    if p.status != "DRAFT":
        raise AppError("INVALID_TRANSITION", "Only drafts can be deleted.")
    if p.created_by != ctx.user_id and not ctx.has("payments.admin"):
        raise AppError("FORBIDDEN", "Only the creator can delete a draft.")
    await sm.transition(s, p, "DELETED", ctx.user.display_name, "Draft deleted", ctx=ctx)


async def recall(s: AsyncSession, ctx: Ctx, p: Payment, reason: str) -> Payment:
    """Recall a wire/instant payment after transmission: sends MT192 / camt.056 (simulated); the hub answers accepted/rejected."""
    if p.rail not in ("wire_domestic", "wire_intl", "instant") or p.status not in ("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED"):
        raise AppError("INVALID_TRANSITION", "Only wires and instant payments that have been sent can be recalled.")
    ctx.need("payments.recall")
    b = dict(p.behaviour_json or {})
    if b.get("recall"):
        raise AppError("CONFLICT", "A recall request is already open for this payment.")
    from app.formats import iso20022 as iso
    from app.formats import swift_mt

    uetr = p.uetr or str(uuid.uuid4())
    p.uetr = uetr
    cam = iso.build_camt056(f"RCL{p.reference}", "DEMOUS33XXX", (p.one_time_payee_json or {}).get("bic") or "CHASUS33", uetr, p.reference, "CUST" if "customer" in reason.lower() else "DUPL")
    mt = swift_mt.build_mt192(f"RCL{p.reference}"[:16], p.reference[:16], "103", date.fromisoformat(p.value_date), "DUPL")
    store.put(f"outbound/{p.company_id}/{p.reference}-recall.xml", cam)
    store.put(f"outbound/{p.company_id}/{p.reference}-recall.mt192", mt.encode())
    b["recall"] = {"requested_at": utcnow().isoformat(), "reason": reason, "due": (utcnow() + timedelta(seconds=45 / max(payment_hub.config.speed, 0.01))).isoformat(), "status": "requested"}
    p.behaviour_json = b
    s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=utcnow(), from_status=p.status, to_status=p.status, actor=ctx.user.display_name,
                       reason=f"Recall requested: {reason}", payload_json={"camt056": True, "mt192": True}))
    await audit(s, ctx, "payment.recall_requested", "payment", p.id, reason=reason)
    return p


async def reverse_ach(s: AsyncSession, ctx: Ctx, p: Payment, reason: str) -> Payment:
    """Reverse an ACH credit within the NACHA 5-banking-day window (duplicate or erroneous entries) - creates reversing entries."""
    ctx.need("payments.reverse.initiate")
    if p.rail != "ach_credit" or p.status != "COMPLETED":
        raise AppError("INVALID_TRANSITION", "Only completed ACH credits can be reversed.")
    done = (p.completed_at or utcnow()).astimezone(clock.tz).date()
    deadline = calendars.next_business_day(calendars.calendar_for("ach"), done, 5)
    if clock.today() > deadline:
        raise AppError("INVALID_TRANSITION", f"The ACH reversal window (5 banking days) ended on {deadline.isoformat()}.")
    if reason.strip().lower() not in ("duplicate", "erroneous", "wrong amount", "wrong account") and len(reason.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Give the reason for the reversal (duplicate or erroneous entry).")
    debit = await s.get(Account, p.debit_account_id)
    await ledger.post_reversal(s, p, debit, reason)
    await sm.transition(s, p, "REVERSED", ctx.user.display_name, f"Reversed: {reason}", {"window_ends": deadline.isoformat()}, ctx=ctx)
    return p


async def repair(s: AsyncSession, ctx: Ctx, p: Payment, changes: dict) -> Payment:
    """PAY-09: repair a FORMAT_REJECTED payment. Re-approval is only required if a money-relevant field changes (amount, account, payee, date)."""
    if p.status != "FORMAT_REJECTED":
        raise AppError("INVALID_TRANSITION", "Only payments rejected for format reasons can be repaired.")
    node = rules.tree_node(p.rail, p.payment_type, p.payment_subtype)
    ctx.need(f"{node['permission']}.edit")
    snap = dict(p.one_time_payee_json or {})
    money = False
    bene_fields = {"bic", "iban", "routing_number", "bank_name", "intermediary_bic", "local_clearing_code", "bank_country", "address", "name"}
    for k, v in changes.items():
        if k in ("bic", "iban", "routing_number", "bank_name", "intermediary_bic", "local_clearing_code", "bank_country", "address"):
            snap[k] = (v.upper() if k in ("bic", "iban", "intermediary_bic") and isinstance(v, str) else v)
        elif k == "account_number":
            from app.core import security

            snap["account_number_enc"], snap["last4"] = security.encrypt(v), v[-4:]
            money = True
        elif k == "name":
            snap["name"], p.payee_name = v, v
            money = True
        elif k in ("remittance_text", "purpose_code", "charges", "customer_reference"):
            setattr(p, k, v)
        elif k == "amount":
            p.amount, p.base_amount = rules.quantize(Decimal(str(v)), p.currency), rules.base_amount(Decimal(str(v)), p.currency)
            money = True
        elif k == "value_date":
            p.value_date = p.effective_date = v
            money = True
        else:
            raise AppError("VALIDATION_ERROR", f"The field '{k}' cannot be repaired here.")
    p.one_time_payee_json = snap
    p.behaviour_json = {**(p.behaviour_json or {}), "format_repaired": True}
    s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=utcnow(), from_status=p.status, to_status=p.status, actor=ctx.user.display_name,
                       reason="Repaired: " + ", ".join(changes), payload_json={"fields": list(changes), "reapproval": money}))
    await audit(s, ctx, "payment.repaired", "payment", p.id, after={"fields": list(changes), "reapproval_required": money})
    if money:
        await sm.transition(s, p, "PENDING_APPROVAL", ctx.user.display_name, "Repaired with a money-relevant change: sent for approval again", ctx=ctx)
        debit = await s.get(Account, p.debit_account_id)
        grp = list((await s.scalars(select(AccountGroupMember.group_id).where(AccountGroupMember.account_id == p.debit_account_id))).all())
        req = await approvals.create_request(s, ctx, "payment", p.id, _facts(p, debit, grp, False), f"{p.reference}: {p.amount:,.2f} {p.currency} to {p.payee_name} (repaired)", p.base_amount, "USD")
        p.approvals_required = sum(lv["k"] for lv in req.levels_json)
        p.approvals_done = 0
    else:
        await sm.transition(s, p, "VALIDATING", ctx.user.display_name, "Repaired: checking the message again", ctx=ctx)
        await validate_and_transmit(s, p, ctx)
    return p


async def copy(s: AsyncSession, ctx: Ctx, p: Payment) -> tuple[Payment, list[str]]:
    body = {"rail": p.rail, "payment_type": p.payment_type, "payment_subtype": p.payment_subtype, "debit_account_id": p.debit_account_id, "credit_account_id": p.credit_account_id, "payee_id": p.payee_id,
            "payee_account_id": p.payee_account_id, "amount": str(p.amount), "currency": p.currency, "purpose_code": p.purpose_code, "remittance_text": p.remittance_text,
            "customer_reference": p.customer_reference, "charges": p.charges, "same_day_ach": p.same_day_ach, "entry_mode": "single", "is_prenote": p.is_prenote}
    if not p.payee_id and p.rail not in ("book", "card"):
        body["one_time_payee"] = _unsnap(p.one_time_payee_json)
    ad = await s.scalar(select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))
    if ad:
        body["addenda"] = ad.fields_json
    return await create(s, ctx, body)


# ---- scheduler entry points --------------------------------------------------------------------------------------------------------
async def release_scheduled(s: AsyncSession) -> int:
    n = 0
    today = clock.today().isoformat()
    for p in (await s.scalars(select(Payment).where(Payment.status == "SCHEDULED", Payment.effective_date <= today))).all():
        await consume(s, p)
        await screen_and_send(s, p, None)
        n += 1
    return n


async def recheck_holds(s: AsyncSession) -> int:
    """Funds holds retry until the cut-off; cool-off holds release when the cool-off ends."""
    n = 0
    for p in (await s.scalars(select(Payment).where(Payment.status == "ON_HOLD", Payment.hold_type.in_(("funds", "cool_off", "warehouse"))))).all():
        if p.hold_type == "warehouse":
            if p.value_date <= clock.today().isoformat():
                p.hold_type = None
                p.behaviour_json = {**(p.behaviour_json or {}), "bank_released": True}
                await sm.transition(s, p, "SCREENING", "system", "Warehouse date reached")
                await screen_and_send(s, p, None)
                n += 1
        elif p.hold_type == "cool_off":
            payee = await s.get(Payee, p.payee_id) if p.payee_id else None
            if payee is None or not payee.cool_off_until or payee.cool_off_until <= utcnow():
                await sm.transition(s, p, "SCREENING", "system", "Cool-off ended")
                await screen_and_send(s, p, None)
                n += 1
        else:
            st = calendars.cutoff_status(rail_cutoff(p.rail, p.same_day_ach), currency=p.currency)
            if st["business_day"] and not st["open"]:
                await sm.transition(s, p, "CANCELLED", "system", "Cancelled: funds did not arrive before the cut-off")
                n += 1
                continue
            debit = await s.get(Account, p.debit_account_id)
            bal = await s.get(AccountBalance, debit.id)
            if bal and bal.current_available + debit.overdraft_limit >= (p.debit_amount or p.amount) + (p.fee_amount or 0):
                await sm.transition(s, p, "SCREENING", "system", "Funds arrived")
                await screen_and_send(s, p, None)
                n += 1
    return n


async def hub_tick(s: AsyncSession) -> int:
    n = await payment_hub.tick(s, sm, ledger)
    n += await _recalls(s)
    return n


async def _recalls(s: AsyncSession) -> int:
    n = 0
    open_recall = func.json_extract(Payment.behaviour_json, "$.recall.status") == "requested"
    for p in (await s.scalars(select(Payment).where(Payment.status.in_(("TRANSMITTED", "ACKNOWLEDGED", "COMPLETED")), Payment.rail.in_(("wire_domestic", "wire_intl", "instant")), open_recall))).all():
        r = (p.behaviour_json or {}).get("recall")
        if r and r["status"] == "requested" and utcnow().isoformat() >= r["due"]:
            accepted = (int(p.amount) % 3) != 0  # deterministic mix for demos
            debit = await s.get(Account, p.debit_account_id)
            b = dict(p.behaviour_json)
            if accepted:
                b["recall"] = {**r, "status": "accepted"}
                p.behaviour_json = b
                if not b.get("debit_returned") and debit:
                    await ledger.post_return(s, p, "RECALL", debit)
                await sm.transition(s, p, "RECALLED", "payment hub", "Recall accepted: funds returned to your account")
            else:
                b["recall"] = {**r, "status": "rejected"}
                p.behaviour_json = b
                s.add(PaymentEvent(id=uuid7(), payment_id=p.id, company_id=p.company_id, at=utcnow(), from_status=p.status, to_status=p.status, actor="payment hub",
                                   reason="Recall rejected: the beneficiary bank has already credited the funds", payload_json={}))
                await alerts.emit(s, "pay.recalled", p.company_id, title=f"Recall rejected for {p.reference}", body="The beneficiary bank refused the recall request.", link=f"/payments/{p.id}")
            n += 1
    return n


_ = (datetime, User, ApprovedBank)
