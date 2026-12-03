"""Addenda entry helper (SPEC_ENHANCEMENTS NOTE-19): builds the addenda text for each ACH type and shows a preview, with the limits the form needs for its counter.
The payment itself still validates addenda in payments.service; this only builds and checks the strings so the user can see them first."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.deps import Ctx, require
from app.core.errors import AppError

router = APIRouter(tags=["addenda"])
LIMITS = {"PPD+": 80, "CCD+": 80, "CTX": 9999}  # characters for one-record types; records for CTX


class Invoice(BaseModel):
    number: str = Field(min_length=1, max_length=22)
    amount: str
    date: str | None = None


class AddendaIn(BaseModel):
    kind: str = Field(pattern="^(PPD\\+|CCD\\+|CTX|TXP|DED|IAT)$")
    text: str | None = None
    raw: str | None = None                     # CTX raw EDI 820 text
    invoices: list[Invoice] = Field(default_factory=list, max_length=9999)
    fields: dict[str, str] = Field(default_factory=dict)


def _money(v: str) -> Decimal:
    try:
        d = Decimal(v)
    except InvalidOperation as e:
        raise AppError("VALIDATION_ERROR", f"'{v}' is not an amount.") from e
    if d <= 0:
        raise AppError("VALIDATION_ERROR", "Amounts must be above zero.")
    return d


def _need(f: dict, names: list[str], what: str) -> None:
    miss = [n for n in names if not f.get(n)]
    if miss:
        raise AppError("VALIDATION_ERROR", f"{what} needs {', '.join(m.replace('_', ' ') for m in miss)}.", {"fields": [{"field": f"fields.{m}", "message": "Required"} for m in miss]})


@router.post("/payments/addenda/preview")
async def preview(body: AddendaIn, ctx: Ctx = Depends(require("payments.view"))):
    """Returns the addenda records exactly as they would be written, plus the character count against the limit."""
    k = body.kind
    if k in ("PPD+", "CCD+"):
        text = (body.text or "").strip()
        if not text:
            raise AppError("VALIDATION_ERROR", "Enter the addenda text.")
        if len(text) > 80:
            raise AppError("VALIDATION_ERROR", f"Addenda text is {len(text)} characters. The limit is 80.")
        return {"kind": k, "records": ["705" + text.ljust(80)], "chars": len(text), "limit": 80}
    if k == "CTX":
        if body.raw:
            segs = [s.strip() for s in body.raw.replace("\n", "~").split("~") if s.strip()]
        else:
            if not body.invoices:
                raise AppError("VALIDATION_ERROR", "Add at least one invoice line, or paste the EDI text.")
            segs = ["ISA*820"] + [f"RMR*IV*{i.number}**{_money(i.amount):.2f}" + (f"*{i.date}" if i.date else "") for i in body.invoices]
        if len(segs) > LIMITS["CTX"]:
            raise AppError("VALIDATION_ERROR", f"A CTX entry holds at most 9,999 addenda records. This has {len(segs)}.")
        recs = ["705" + s[:80].ljust(80) for s in segs]
        total = sum((_money(i.amount) for i in body.invoices), Decimal(0))
        return {"kind": k, "records": recs, "count": len(recs), "limit": LIMITS["CTX"], "invoice_total": format(total, "f")}
    f = body.fields
    if k == "TXP":
        _need(f, ["taxpayer_id", "tax_type_code", "period_end"], "A tax payment")
        s = f"TXP*{f['taxpayer_id']}*{f['tax_type_code']}*{f['period_end']}*{f.get('amount_type', 'T')}*{_money(f.get('amount', '1')):.2f}"
        return {"kind": k, "records": ["705" + (s + "\\")[:80].ljust(80)], "preview": s}
    if k == "DED":
        _need(f, ["case_id", "employee_name", "pay_date", "fips_code"], "A child support payment")
        s = f"DED*{f['fips_code']}*{f['case_id']}*{f['employee_name']}*{f['pay_date']}*{f.get('ssn', 'XXXXXXXXX')}"
        return {"kind": k, "records": ["705" + (s + "\\")[:80].ljust(80)], "preview": s}
    _need(f, ["originator_name", "originator_address", "originator_country", "receiver_name", "receiver_address", "receiver_country", "receiving_bank_name", "receiving_bank_id"], "An IAT entry")
    recs = [f"710{f['originator_name'][:35]:<35}", f"711{f['originator_address'][:35]:<35}{f['originator_country'][:2]}", f"712{f['receiving_bank_name'][:35]:<35}{f['receiving_bank_id'][:34]}",
            f"713{f['receiver_name'][:35]:<35}", f"714{f['receiver_address'][:35]:<35}{f['receiver_country'][:2]}"]
    return {"kind": k, "records": recs, "count": len(recs)}
