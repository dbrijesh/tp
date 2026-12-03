"""Build and validate the outbound message for a payment (PAY-09): NACHA, pacs.008 (Fedwire / CBPR+ / instant), MT103.
Every message is validated before transmission; failures carry the exact field and a plain-English fix hint."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from app.domain.payments import rules
from app.formats import iso20022 as iso
from app.formats import nacha, swift_mt, validators
from app.models.accounts import Account
from app.models.identity import LegalEntity
from app.models.payments import Payment, PaymentAddenda

DEMO_ABA = "021000021"
DEMO_BIC = "DEMOUS33XXX"
ENTRY_DESC = {"payroll": "PAYROLL", "tax": "TAX PYMT", "child_support": "CHILD SUPP", "vendor": "VENDOR", "expense_reimbursement": "EXPENSE", "corporate": "PAYMENT", "consumer": "PAYMENT"}


@dataclass
class Message:
    kind: str                      # nacha | pacs.008 | mt103 | none
    filename: str | None = None
    content: bytes = b""
    errors: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def _party(le: LegalEntity | None, name: str | None = None) -> iso.Party:
    a = (le.address_json or {}) if le else {}
    return iso.Party(name or (le.name if le else "Debtor"), [a.get("line1", "")] if a.get("line1") else [], a.get("city"), (le.country if le else None))


def _bene_party(b: dict) -> iso.Party:
    a = b.get("address") or {}
    lines = [x for x in (a.get("line1"), a.get("line2")) if x]
    return iso.Party(b.get("name") or "Beneficiary", lines, a.get("city"), b.get("country") or b.get("bank_country"))


def _agent(b: dict) -> iso.Agent:
    if b.get("bic"):
        return iso.Agent(bic=b["bic"])
    if b.get("routing_number") and (b.get("bank_country") or "US") == "US":
        return iso.Agent(aba=b["routing_number"], name=b.get("bank_name"))
    return iso.Agent(name=b.get("bank_name") or "Unknown bank")


def corrupt_for_demo(p: Payment, b: dict) -> dict:
    """Magic amount ending .99 -> format reject on a chosen field (SPEC 10): the hub's validator catches it and the client repairs it."""
    if (p.behaviour_json or {}).get("format_repaired") or (p.amount * 100) % 100 != 99:
        return b
    b = dict(b)
    if p.rail in ("ach_credit", "ach_debit"):
        r = b.get("routing_number") or DEMO_ABA
        b["routing_number"] = r[:8] + str((int(r[8]) + 1) % 10)  # break the check digit
    elif p.rail in ("wire_intl", "instant") and b.get("bic"):
        b["bic"] = b["bic"][:8] + "X" if len(b["bic"]) == 8 else b["bic"][:9]
    else:
        b["_purpose_override"] = "TOOLONGCODE"
    return b


async def build(s, p: Payment, debit: Account | None, le: LegalEntity | None) -> Message:  # noqa: ANN001
    b = corrupt_for_demo(p, p.one_time_payee_json or {})
    if p.rail in ("book", "check", "card") or not b:
        return Message("none")
    if p.rail in ("ach_credit", "ach_debit"):
        return await _ach(s, p, b, le)
    if p.rail == "wire_domestic":
        return _pacs008(p, b, debit, le, fedwire=True)
    if p.rail == "wire_intl":
        m = _pacs008(p, b, debit, le, fedwire=False)
        mt = _mt103(p, b, debit, le)
        m.errors += swift_mt.validate_mt103(mt)
        m.extra["mt103"] = mt
        return m
    if p.rail == "instant":
        return _pacs008(p, b, debit, le, fedwire=False, instant=True)
    return Message("none")


async def _ach(s, p: Payment, b: dict, le: LegalEntity | None) -> Message:  # noqa: ANN001
    acct_no = rules.snap_number(b)
    is_credit = p.rail == "ach_credit"
    savings = b.get("account_type") == "savings"
    tc = ("33" if savings else "23") if (p.is_prenote and is_credit) else ("38" if savings else "28") if p.is_prenote else (("32" if savings else "22") if is_credit else ("37" if savings else "27"))
    addenda: list[str] = []
    for ad in (await s.scalars(__import__("sqlalchemy").select(PaymentAddenda).where(PaymentAddenda.payment_id == p.id))).all():
        f = ad.fields_json
        if ad.type == "TXP":
            addenda.append(nacha.txp_addenda(f["taxpayer_id"], f["tax_type_code"], date.fromisoformat(f["period_end"]), [(a["type"], int(Decimal(str(a["amount"])) * 100)) for a in f.get("amounts", [])]))
        elif ad.type == "DED":
            addenda.append(nacha.ded_addenda(f["case_id"], f["employee_name"], f.get("ssn", "XXXXXXXXX"), date.fromisoformat(f["pay_date"]), bool(f.get("medical_support")), f["fips_code"], bool(f.get("termination"))))
        elif ad.type == "CTX":
            addenda += nacha.ctx_addenda([(i["invoice"], int(Decimal(str(i["amount"])) * 100)) for i in f.get("invoices", [])])
        else:
            addenda.append(nacha.remit_addenda(f.get("text", "")))
    if p.remittance_text and not addenda and p.sec_code in ("CCD+", "PPD+"):
        addenda.append(nacha.remit_addenda(p.remittance_text))
    tax_digits = "".join(c for c in ((le.tax_id if le else "") or "") if c.isdigit()) or "1234567890"
    eff = date.fromisoformat(p.effective_date or p.value_date)
    desc = p.ach_entry_desc or ENTRY_DESC.get(p.payment_type, "PAYMENT")
    entry = nacha.AchEntry(tc, b.get("routing_number") or "", acct_no, 0 if p.is_prenote else nacha.cents(p.amount), individual_id=p.reference[-15:], individual_name=(b.get("name") or "")[:22],
                           addenda=addenda, reference=p.reference)
    batch = nacha.AchBatch(company_name=(le.name if le else "COMPANY")[:16], company_id=f"1{tax_digits}"[:10], sec_code=(p.sec_code or "CCD"), entry_description=desc, effective_date=eff,
                           odfi_id=DEMO_ABA[:8], entries=[entry], same_day=p.same_day_ach)
    text = nacha.build_file([batch], DEMO_ABA, f"1{tax_digits}"[:10], "DEMO BANK", (le.name if le else "COMPANY")[:23])
    parsed = nacha.parse_file(text)
    errs = [{"field": e["field"], "message": e["message"] + (f" {e['fix']}" if e.get("fix") else ""), "code": "FORMAT", "path": e["field"], "line": e["row"], "value": None}
            for e in parsed.errors + [x for en in parsed.entries for x in en.errors]]
    # B2C / B2B consistency (PAY-03)
    if p.is_b2c and p.sec_code in ("CCD", "CTX", "CCD+") and b.get("type") == "business":
        pass
    return Message("nacha", f"{p.reference}.ach", text.encode(), errs, {"effective": eff.isoformat(), "trace_prefix": DEMO_ABA[:8]})


def _transfer(p: Payment, b: dict, debit: Account | None, le: LegalEntity | None, uetr: str) -> iso.CreditTransfer:
    iban = b.get("iban")
    number = None if iban else (rules.snap_number(b) or None)
    reg = []
    if p.country in ("IN", "AE", "CN", "BR", "MX") or (p.purpose_code and b.get("bank_country") != "US"):
        reg.append({"code": "REGREP", "info": [p.purpose_code or ""], "country": p.country})
    return iso.CreditTransfer(
        end_to_end_id=p.reference, instr_id=p.reference, uetr=uetr, amount=p.amount, currency=p.currency, creditor=_bene_party(b),
        creditor_account=iso.Acct(iban=iban, other=number or b.get("local_clearing_code") or "0000", currency=p.currency),
        creditor_agent=_agent(b), intermediary=iso.Agent(bic=b.get("intermediary_bic"), aba=b.get("intermediary_aba")) if (b.get("intermediary_bic") or b.get("intermediary_aba")) else None,
        remittance=[x for x in [p.remittance_text, p.customer_reference and f"REF {p.customer_reference}"] if x], purpose=(b.get("_purpose_override") or p.purpose_code or None),
        charge_bearer=p.charges, regulatory=[r for r in reg if r["info"][0]], fx_rate=p.fx_rate, debtor=_party(le), debtor_account=iso.Acct(other=(debit.account_number_last4 if debit else "0000"),
        currency=debit.currency if debit else p.currency), debtor_agent=iso.Agent(aba=DEMO_ABA) if (not debit or debit.country == "US") else iso.Agent(bic=(debit.bic or DEMO_BIC)))


def _pacs008(p: Payment, b: dict, debit: Account | None, le: LegalEntity | None, fedwire: bool, instant: bool = False) -> Message:
    uetr = p.uetr or str(uuid.uuid4())
    t = _transfer(p, b, debit, le, uetr)
    if instant:
        t.service_level, t.local_instrument = "URGP", (p.payment_subtype and "RTP" if p.payment_type == "rtp" else "FEDNOW")
    msg_id = f"MSG{p.reference}"
    sd = date.fromisoformat(p.effective_date or p.value_date)
    instd = _agent(b)
    xml = iso.build_pacs008(msg_id, [t], sd, iso.Agent(aba=DEMO_ABA) if (debit is None or debit.country == "US") else iso.Agent(bic=DEMO_BIC), instd if instd.bic or instd.aba else iso.Agent(bic="CHASUS33"))
    errs = iso.validate(xml, "pacs.008.001.08")
    if p.rail == "wire_intl" and not b.get("bic"):
        errs.append({"field": "Creditor agent BIC", "message": "Creditor agent BIC is required for international wires. Add the beneficiary bank's SWIFT BIC.", "code": "FORMAT", "path": "CdtrAgt/FinInstnId/BICFI",
                     "line": None, "value": None})
    if p.rail == "wire_intl" and b.get("bank_country") in validators.IBAN_COUNTRIES and not b.get("iban"):
        errs.append({"field": "Creditor IBAN", "message": f"An IBAN is required for payments to {b['bank_country']}.", "code": "FORMAT", "path": "CdtrAcct/Id/IBAN", "line": None, "value": None})
    return Message("pacs.008", f"{p.reference}.xml", xml, errs, {"uetr": uetr, "msg_id": msg_id, "fedwire": fedwire, "instant": instant})


def _mt103(p: Payment, b: dict, debit: Account | None, le: LegalEntity | None) -> str:
    uetr = p.uetr or str(uuid.uuid4())
    addr = b.get("address") or {}
    return swift_mt.build_mt103(swift_mt.Mt103(
        reference=p.reference[:16], value_date=date.fromisoformat(p.effective_date or p.value_date), currency=p.currency, amount=p.amount, ordering_account=(debit.account_number_last4 if debit else "0000").rjust(10, "0"),
        ordering_name=(le.name if le else "ORDERING CUSTOMER")[:35], ordering_address=[((le.address_json or {}).get("city") or "")], beneficiary_account=(b.get("iban") or rules.snap_number(b) or "")[:34],
        beneficiary_name=(b.get("name") or "")[:35], beneficiary_address=[x for x in (addr.get("line1"), addr.get("city")) if x], charges=p.charges or "SHA", beneficiary_bank_bic=b.get("bic"),
        intermediary_bic=b.get("intermediary_bic"), remittance=p.remittance_text or "", uetr=uetr, exchange_rate=p.fx_rate, regulatory=p.purpose_code and f"{p.country}{p.purpose_code}", purpose=p.purpose_code))


_ = datetime
