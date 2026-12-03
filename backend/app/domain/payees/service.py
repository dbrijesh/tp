"""Payees, beneficiary banks and counterparties (PAYEE-01..09): approvals, bank approval, verification, cool-off, screening."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.audit import audit
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.domain.approvals import service as approvals
from app.formats import validators
from app.models.payments import ApprovedBank, BankDirectory, Payee, PayeeAccount, Payment
from app.simulators import verification


def validate_account(a: dict) -> list[str]:
    """Format checks for one payee account; returns plain-language problems."""
    probs = []
    cc = (a.get("bank_country") or "US").upper()
    if cc == "US" and a.get("routing_number") and not validators.aba_valid(a["routing_number"]):
        probs.append("The ABA routing number fails the check-digit test. Check it with the payee.")
    if cc == "US" and not a.get("routing_number") and not a.get("bic"):
        probs.append("A US account needs an ABA routing number (or a BIC for wires).")
    if a.get("iban") and not validators.iban_valid(a["iban"]):
        probs.append("The IBAN is not valid (country, length or check digits).")
    if cc in validators.IBAN_COUNTRIES and not a.get("iban"):
        probs.append(f"An IBAN is required for payments to {cc}.")
    if a.get("bic") and not validators.bic_valid(a["bic"]):
        probs.append(validators.bic_hint(a["bic"]) or "BIC is not valid.")
    if cc not in ("US",) and cc not in validators.IBAN_COUNTRIES:
        ok, msg = validators.local_code_valid(cc, a.get("local_clearing_code") or "")
        if cc in validators.LOCAL_CODE_RULES and not ok:
            probs.append(msg or "The local clearing code is not valid.")
    if not a.get("account_number") and not a.get("iban"):
        probs.append("An account number or IBAN is required.")
    return probs


def bank_identifier(a: dict) -> tuple[str, str] | None:
    if a.get("routing_number") and (a.get("bank_country") or "US").upper() == "US":
        return a["routing_number"], "aba"
    if a.get("bic"):
        return a["bic"].upper()[:8] + (a["bic"].upper()[8:] or ""), "bic"
    return None


async def ensure_bank(s: AsyncSession, ctx: Ctx, a: dict) -> ApprovedBank | None:
    """PAYEE-02: a bank not yet used by the company joins the approved list, which needs its own approval (first-time setup)."""
    ident = bank_identifier(a)
    if not ident:
        return None
    ident_val, ident_type = ident
    from app.sam import admin as sam_admin

    await sam_admin.assert_bank_allowed(s, ident_val)
    key = ident_val[:8] if ident_type == "bic" else ident_val
    row = (await s.scalars(select(ApprovedBank).where(ApprovedBank.company_id == ctx.company_id, ApprovedBank.bank_identifier.like(f"{key}%")))).first()
    if row:
        return row
    bd = await s.scalar(select(BankDirectory).where(BankDirectory.identifier.like(f"{key}%"), BankDirectory.type == ident_type))
    row = ApprovedBank(id=uuid7(), company_id=ctx.company_id, bank_identifier=ident_val, identifier_type=ident_type, bank_name=(bd.name if bd else a.get("bank_name")),
                       status="pending", created_by=ctx.user_id)
    s.add(row)
    await s.flush()
    req = await approvals.create_request(s, ctx, "bank", row.id, {"object": "bank"}, f"New beneficiary bank: {row.bank_name or ident_val}")
    if req.status == "approved":
        pass  # callback already activated it
    return row


@approvals.on_approved("bank")
async def _bank_approved(s: AsyncSession, req: Any, ctx: Ctx | None) -> None:
    b = await s.get(ApprovedBank, req.object_id)
    if b:
        b.status = "active"
        await audit(s, ctx, "bank.approved", "approved_bank", b.id, after={"bank": b.bank_name}, company_id=b.company_id)


@approvals.on_rejected("bank")
async def _bank_rejected(s: AsyncSession, req: Any, ctx: Ctx | None) -> None:
    b = await s.get(ApprovedBank, req.object_id)
    if b:
        b.status = "rejected"


def account_dict(a: PayeeAccount) -> dict:
    return {"id": a.id, "rail_set": a.rail_set, "last4": a.last4, "number_masked": f"••••{a.last4}", "routing_number": a.routing_number, "bic": a.bic,
            "iban_masked": f"{a.iban[:4]}••••{a.iban[-4:]}" if a.iban else None, "local_clearing_code": a.local_clearing_code, "bank_name": a.bank_name, "bank_country": a.bank_country,
            "intermediary_bic": a.intermediary_bic, "currency": a.currency, "account_type": a.account_type, "active": a.active}


async def payee_dict(s: AsyncSession, p: Payee, with_accounts: bool = True) -> dict:
    d = {"id": p.id, "name": p.name, "type": p.type, "status": p.status, "email": p.email, "country": p.country, "tags": p.tags_json or [], "default_rail": p.default_rail,
         "verification": p.verification_json or {}, "cool_off_until": p.cool_off_until.isoformat() if p.cool_off_until else None, "in_cool_off": bool(p.cool_off_until and p.cool_off_until > utcnow()),
         "screening_status": p.screening_status, "last_paid_at": p.last_paid_at.isoformat() if p.last_paid_at else None, "address": p.address_json, "created_at": p.created_at.isoformat(),
         "pending_change": bool(p.pending_change_json), "version": p.version}
    if with_accounts:
        accts = (await s.scalars(select(PayeeAccount).where(PayeeAccount.payee_id == p.id, PayeeAccount.active.is_(True)))).all()
        d["accounts"] = [account_dict(a) for a in accts]
    return d


async def usage_stats(s: AsyncSession, ctx: Ctx, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    year = f"{clock.today().year}-01-01"
    from sqlalchemy import BigInteger, type_coerce

    from app.core.types import from_minor

    rows = (await s.execute(select(Payment.payee_id, func.count(), func.max(Payment.value_date), func.sum(type_coerce(Payment.base_amount, BigInteger)))
                            .where(Payment.company_id.in_(ctx.company_ids), Payment.payee_id.in_(ids), Payment.status.in_(("COMPLETED", "TRANSMITTED", "ACKNOWLEDGED")))
                            .group_by(Payment.payee_id))).all()
    ytd = dict((await s.execute(select(Payment.payee_id, func.sum(type_coerce(Payment.base_amount, BigInteger))).where(
        Payment.company_id.in_(ctx.company_ids), Payment.payee_id.in_(ids), Payment.status == "COMPLETED", Payment.value_date >= year).group_by(Payment.payee_id))).all())
    return {pid: {"payments": n, "last_paid": last, "total_ytd": format(from_minor(ytd.get(pid)) or Decimal(0), "f")} for pid, n, last, _t in rows}


async def screen(s: AsyncSession, company_id: str | None, object_type: str, object_id: str, names: list[tuple[str, str]]) -> list[dict]:
    """Sanctions screening hook (FRD-11). Returns hits; the sanctions module owns the logic."""
    try:
        from app.domain.fraud import sanctions

        return await sanctions.screen_parties(s, company_id, object_type, object_id, names)
    except ModuleNotFoundError:
        return []


async def create_payee(s: AsyncSession, ctx: Ctx, body: dict) -> tuple[Payee, list[str]]:
    """Create under approval (PAYEE-03). Returns (payee, warnings)."""
    warns: list[str] = []
    for i, a in enumerate(body.get("accounts", [])):
        probs = validate_account(a)
        if probs:
            raise AppError("VALIDATION_ERROR", f"Account {i + 1}: {probs[0]}", {"fields": [{"field": f"accounts.{i}", "message": m} for m in probs]})
    exists = await s.scalar(select(Payee.id).where(Payee.company_id == ctx.company_id, func.lower(Payee.name) == body["name"].lower(), Payee.status != "deleted"))
    if exists:
        raise AppError("CONFLICT", f"A payee named '{body['name']}' already exists.")
    p = Payee(id=uuid7(), company_id=ctx.company_id, name=body["name"], type=body.get("type", "business"), address_json=body.get("address") or {}, email=body.get("email"), tax_id=body.get("tax_id"),
              status="pending_approval", tags_json=body.get("tags", []), default_rail=body.get("default_rail"), country=(body.get("country") or "US").upper(), created_by=ctx.user_id)
    s.add(p)
    await s.flush()
    first = None
    for a in body.get("accounts", []):
        acct = await _add_account(s, ctx, p, a)
        first = first or acct
    ver = verification.verify(p.name, (body.get("accounts") or [{}])[0].get("account_number"), (body.get("accounts") or [{}])[0].get("routing_number"))
    p.verification_json = {**ver, "at": utcnow().isoformat()}
    if ver["result"] != "match":
        warns.append(f"Account verification: {ver['result'].replace('_', ' ')} ({ver['reason']})")
    hits = await screen(s, ctx.company_id, "payee", p.id, [(p.name, "payee")])
    if hits:
        p.screening_status = "hit"
        warns.append("Name screening returned a potential match. Compliance will review it before the payee can be used.")
    req = await approvals.create_request(s, ctx, "payee", p.id, {"object": "payee", "new_payee": True, "country": p.country}, f"New payee: {p.name}")
    p.pending_change_json = {"action": "create", "request_id": req.id}
    if req.status == "approved":
        p.pending_change_json = None
    await audit(s, ctx, "payee.created", "payee", p.id, after={"name": p.name, "status": p.status, "verification": ver["result"]})
    return p, warns


async def _add_account(s: AsyncSession, ctx: Ctx, p: Payee, a: dict) -> PayeeAccount:
    num = (a.get("account_number") or a.get("iban") or "").replace(" ", "")
    acct = PayeeAccount(id=uuid7(), company_id=ctx.company_id, payee_id=p.id, rail_set=a.get("rail_set") or ["ach_credit", "wire_domestic"], account_number_enc=security.encrypt(num) if num else None,
                        last4=num[-4:] if num else "", routing_number=a.get("routing_number"), bic=(a.get("bic") or None) and a["bic"].upper(), iban=(a.get("iban") or None) and a["iban"].replace(" ", "").upper(),
                        local_clearing_code=a.get("local_clearing_code"), bank_name=a.get("bank_name"), bank_country=(a.get("bank_country") or "US").upper(), intermediary_bic=a.get("intermediary_bic"),
                        currency=a.get("currency", "USD"), account_type=a.get("account_type", "checking"), created_by=ctx.user_id)
    s.add(acct)
    await ensure_bank(s, ctx, {**a, "bank_country": acct.bank_country})
    return acct


@approvals.on_approved("payee")
async def _payee_approved(s: AsyncSession, req: Any, ctx: Ctx | None) -> None:
    p = await s.get(Payee, req.object_id)
    if p is None:
        return
    chg = p.pending_change_json or {}
    if chg.get("action") == "create":
        p.status = "active" if p.screening_status != "hit" else "pending_approval"
    elif chg.get("action") == "edit":
        await _apply_edit(s, p, chg["payload"], req.company_id)
    p.pending_change_json = None
    p.version += 1
    await audit(s, ctx, "payee.approved", "payee", p.id, after={"status": p.status}, company_id=p.company_id)


@approvals.on_rejected("payee")
async def _payee_rejected(s: AsyncSession, req: Any, ctx: Ctx | None) -> None:
    p = await s.get(Payee, req.object_id)
    if p is None:
        return
    if (p.pending_change_json or {}).get("action") == "create":
        p.status = "deleted"
    p.pending_change_json = None
    await audit(s, ctx, "payee.rejected", "payee", p.id, company_id=p.company_id)


async def _apply_edit(s: AsyncSession, p: Payee, payload: dict, company_id: str) -> None:
    bank_changed = False
    for k in ("name", "email", "tax_id", "tags", "default_rail", "type"):
        if k in payload and payload[k] is not None:
            setattr(p, {"tags": "tags_json"}.get(k, k), payload[k])
    if payload.get("address"):
        p.address_json = payload["address"]
    for ch in payload.get("accounts", []):
        if ch.get("id"):
            acct = await s.get(PayeeAccount, ch["id"])
            if acct and acct.payee_id == p.id:
                if ch.get("remove"):
                    acct.active = False
                    bank_changed = True
                    continue
                for k in ("routing_number", "bic", "iban", "local_clearing_code", "bank_name", "bank_country", "intermediary_bic", "currency", "rail_set"):
                    if k in ch and ch[k] is not None and getattr(acct, k) != ch[k]:
                        setattr(acct, k, ch[k])
                        bank_changed = True
                if ch.get("account_number"):
                    num = ch["account_number"]
                    acct.account_number_enc, acct.last4 = security.encrypt(num), num[-4:]
                    bank_changed = True
        else:
            from types import SimpleNamespace

            ctx = SimpleNamespace(company_id=company_id, user_id=p.created_by)
            await _add_account(s, ctx, p, ch)  # type: ignore[arg-type]
            bank_changed = True
    if bank_changed:  # PAYEE-05: bank detail change protection (business email compromise)
        company = await s.get(__import__("app.models.identity", fromlist=["Company"]).Company, company_id)
        hours = int((company.settings_json or {}).get("payee_cool_off_hours", 24))
        p.cool_off_until = utcnow() + timedelta(hours=hours)
        await alerts.emit(s, "sec.payee_bank_changed", company_id, title=f"Bank details changed for payee {p.name}",
                          body=f"Payments to the new details are held for {hours} hours (cool-off). If this was not expected, contact the bank.", link=f"/payees/{p.id}", force_channels=["email", "sms"])


async def request_edit(s: AsyncSession, ctx: Ctx, p: Payee, payload: dict) -> dict:
    sensitive = any(k in payload for k in ("name", "email", "tax_id", "accounts", "address", "type"))
    if not sensitive:  # tags / default rail only
        await _apply_edit(s, p, payload, ctx.company_id)
        p.version += 1
        return {"status": "applied"}
    if p.pending_change_json:
        raise AppError("CONFLICT", "This payee already has a change waiting for approval.")
    for i, a in enumerate(payload.get("accounts", [])):
        if not a.get("remove") and not a.get("id"):
            probs = validate_account(a)
            if probs:
                raise AppError("VALIDATION_ERROR", f"Account {i + 1}: {probs[0]}")
    req = await approvals.create_request(s, ctx, "payee", p.id, {"object": "payee", "new_payee": False, "country": p.country}, f"Change to payee: {p.name}")
    p.pending_change_json = {"action": "edit", "payload": payload, "request_id": req.id}
    if req.status == "approved":
        pass
    await audit(s, ctx, "payee.edit_requested", "payee", p.id, after={"fields": list(payload)})
    hits = await screen(s, ctx.company_id, "payee", p.id, [(payload.get("name") or p.name, "payee")]) if payload.get("name") else []
    return {"status": "pending_approval", "request_id": req.id, "screening_hit": bool(hits)}


async def usable(s: AsyncSession, ctx: Ctx, payee_id: str, rail: str, payee_account_id: str | None = None, prenote: bool = False) -> tuple[Payee, PayeeAccount]:
    """Checks used before a payment: active payee, account supports the rail, bank approved, screening clear."""
    p = await s.get(Payee, payee_id)
    if p is None or p.company_id not in ctx.company_ids or p.status == "deleted":
        raise AppError("NOT_FOUND", "Payee not found.")
    if p.status != "active":
        raise AppError("PAYEE_NOT_APPROVED", f"{p.name} is {p.status.replace('_', ' ')}.")
    stmt = select(PayeeAccount).where(PayeeAccount.payee_id == p.id, PayeeAccount.active.is_(True))
    if payee_account_id:
        stmt = stmt.where(PayeeAccount.id == payee_account_id)
    accts = (await s.scalars(stmt)).all()
    rail_key = {"ach_credit": "ach_credit", "ach_debit": "ach_debit", "wire_domestic": "wire_domestic", "wire_intl": "wire_intl", "instant": "instant"}.get(rail, rail)
    acct = next((a for a in accts if rail_key in (a.rail_set or [])), None) or (accts[0] if accts and payee_account_id else None)
    if acct is None:
        raise AppError("VALIDATION_ERROR", f"{p.name} has no account set up for this payment type. Add one on the payee first.")
    if acct.status == "hold":  # NOTE-18: stays on templates and lists, excluded from batches
        raise AppError("VALIDATION_ERROR", f"{p.name}'s account is on hold, so it was skipped. Set it to active to pay it.")
    if acct.status == "prenote" and not prenote:
        raise AppError("VALIDATION_ERROR", f"{p.name}'s account is waiting for its prenote to mature (ready {acct.prenote_matures_on or 'soon'}). Live payments are blocked until then.")
    if acct.status == "prenote_failed" and not prenote:
        raise AppError("VALIDATION_ERROR", f"The prenote for {p.name}'s account came back with return code {acct.prenote_return_code or 'unknown'}. Fix the account details and send a new prenote.")
    ident = bank_identifier({"routing_number": acct.routing_number, "bic": acct.bic, "bank_country": acct.bank_country})
    if ident:
        key = ident[0][:8] if ident[1] == "bic" else ident[0]
        b = (await s.scalars(select(ApprovedBank).where(ApprovedBank.company_id == p.company_id, ApprovedBank.bank_identifier.like(f"{key}%")))).first()
        if b is None or b.status != "active":
            raise AppError("BANK_NOT_APPROVED", f"The beneficiary bank {acct.bank_name or ''} is waiting for approval for your company.")
    return p, acct


# ---- NOTE-30: side-by-side review of a pending change ---------------------------------------------------------------------------------
LABELS = {"name": "Name", "type": "Type", "email": "Email", "tax_id": "Tax ID", "routing_number": "Routing number", "bic": "SWIFT/BIC", "iban": "IBAN", "local_clearing_code": "Clearing code", "bank_name": "Bank name",
          "bank_country": "Bank country", "intermediary_bic": "Intermediary bank", "currency": "Currency", "rail_set": "Used for", "account_number": "Account number"}
BANK_FIELDS = ("routing_number", "bic", "iban", "local_clearing_code", "bank_name", "bank_country", "intermediary_bic", "currency", "rail_set")


def _mask_tail(v: str | None) -> str | None:
    return f"\u2022\u2022\u2022\u2022{v[-4:]}" if v else None


async def review(s: AsyncSession, p: Payee) -> dict:
    """What a change would alter, side by side, with bank-detail changes flagged. Account and tax numbers are shown masked."""
    chg = p.pending_change_json or {}
    rows: list[dict] = []
    if chg.get("action") == "create":
        return {"kind": "new", "changes": [], "verification": p.verification_json or {}, "request_id": chg.get("request_id"), "cool_off_hours": None, "bank_details_change": False}
    payload = chg.get("payload") or {}
    for k in ("name", "type", "email"):
        if payload.get(k) is not None and payload[k] != getattr(p, k):
            rows.append({"field": k, "label": LABELS[k], "current": getattr(p, k), "proposed": payload[k], "bank_detail": False})
    if payload.get("tax_id") is not None:
        rows.append({"field": "tax_id", "label": LABELS["tax_id"], "current": _mask_tail(getattr(p, "tax_id", None)) or None, "proposed": _mask_tail(payload["tax_id"]), "bank_detail": False})
    for k, v in (payload.get("address") or {}).items():
        cur = (p.address_json or {}).get(k)
        if v != cur:
            rows.append({"field": f"address.{k}", "label": f"Address: {k.replace('_', ' ')}", "current": cur, "proposed": v, "bank_detail": False})
    for ch in payload.get("accounts", []):
        acct = await s.get(PayeeAccount, ch["id"]) if ch.get("id") else None
        who = f"Account \u2022\u2022\u2022\u2022{acct.last4}" if acct else "New account"
        if acct is not None and acct.payee_id != p.id:
            continue
        if ch.get("remove"):
            rows.append({"field": "account", "label": who, "current": "In use", "proposed": "Removed", "bank_detail": True})
            continue
        if acct is None:
            rows.append({"field": "account", "label": who, "current": None, "proposed": f"{ch.get('bank_name') or ch.get('bic') or ch.get('routing_number') or 'New bank'} {_mask_tail(ch.get('account_number') or ch.get('iban')) or ''}".strip(), "bank_detail": True})
            continue
        for k in BANK_FIELDS:
            if ch.get(k) is not None and getattr(acct, k) != ch[k]:
                cur, new = getattr(acct, k), ch[k]
                if k == "iban":
                    cur, new = _mask_tail(cur), _mask_tail(new)
                rows.append({"field": f"{acct.id}.{k}", "label": f"{who}: {LABELS[k]}", "current": cur, "proposed": new, "bank_detail": True})
        if ch.get("account_number"):
            rows.append({"field": f"{acct.id}.account_number", "label": f"{who}: {LABELS['account_number']}", "current": _mask_tail(f"x{acct.last4}"), "proposed": _mask_tail(ch["account_number"]), "bank_detail": True})
    from app.models.identity import Company

    company = await s.get(Company, p.company_id)
    bank = any(r["bank_detail"] for r in rows)
    return {"kind": "change", "changes": rows, "bank_details_change": bank, "cool_off_hours": int((company.settings_json or {}).get("payee_cool_off_hours", 24)) if bank else None,
            "verification": p.verification_json or {}, "request_id": chg.get("request_id")}
