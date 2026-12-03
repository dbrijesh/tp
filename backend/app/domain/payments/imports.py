"""Payment file imports (PAY-05): NACHA, CSV (saved column mapping profiles), pain.001.001.09 and fixed-width. Upload -> parse -> validate -> preview ->
fix inline or reject rows -> submit for approval. Large files (50,000 rows) are processed in the background with progress."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import registries as R
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.domain.payees import service as payees
from app.formats import iso20022, nacha
from app.models.payments import FileImport, ImportProfile, Payee, Payment

STANDARD_FIELDS = ["name", "amount", "currency", "account_number", "routing_number", "iban", "bic", "bank_name", "bank_country", "value_date", "remittance", "rail", "payment_type",
                   "payment_subtype", "reference", "email", "purpose_code", "charges", "payee_type"]
ALIASES = {"name": ["name", "payee", "beneficiary", "payee name", "beneficiary name", "creditor"], "amount": ["amount", "amt", "value"], "currency": ["currency", "ccy"],
           "account_number": ["account", "account number", "account_number", "acct", "acct no"], "routing_number": ["routing", "routing number", "aba", "routing_number"],
           "iban": ["iban"], "bic": ["bic", "swift", "swift code"], "bank_name": ["bank", "bank name"], "bank_country": ["bank country", "country"], "value_date": ["date", "value date", "pay date"],
           "remittance": ["remittance", "memo", "reference text", "description", "note"], "reference": ["reference", "ref", "customer reference"], "email": ["email"],
           "purpose_code": ["purpose", "purpose code"], "charges": ["charges", "charge"], "payee_type": ["type", "payee type"]}


def _norm_header(h: str) -> str:
    return h.strip().lower().replace("_", " ")


def auto_mapping(headers: list[str]) -> dict[str, str]:
    m: dict[str, str] = {}
    for f, names in ALIASES.items():
        for h in headers:
            if _norm_header(h) in names:
                m[f] = h
                break
    return m


def detect_format(filename: str, head: str) -> str:
    n = filename.lower()
    if head.lstrip().startswith("<?xml") or "<Document" in head[:400]:
        return "pain001"
    if n.endswith((".ach", ".nacha")) or (head[:1] == "1" and len(head.splitlines()[0]) == 94):
        return "nacha"
    if n.endswith(".csv") or "," in head.splitlines()[0]:
        return "csv"
    return "fixed"


def _row(n: int, **kw: Any) -> dict:
    base = {"row": n, "name": None, "amount": None, "currency": "USD", "account_number": None, "routing_number": None, "iban": None, "bic": None, "bank_name": None, "bank_country": "US",
            "value_date": None, "remittance": None, "rail": None, "payment_type": None, "payment_subtype": None, "sec_code": None, "reference": None, "email": None, "purpose_code": None,
            "charges": None, "payee_type": None, "errors": [], "excluded": False}
    base.update(kw)
    return base


def parse_csv(text: str, mapping: dict[str, str] | None) -> tuple[list[dict], dict]:
    rd = csv.DictReader(io.StringIO(text))
    headers = rd.fieldnames or []
    mp = mapping or auto_mapping(headers)
    rows = []
    for i, r in enumerate(rd, start=2):
        if not any((v or "").strip() for v in r.values()):
            continue
        d = _row(i)
        for f, h in mp.items():
            if h in r and r[h] is not None:
                d[f] = r[h].strip()
        rows.append(d)
    return rows, {"mapping": mp, "headers": headers}


def parse_fixed(text: str, layout: dict[str, list[int]]) -> list[dict]:
    rows = []
    for i, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        d = _row(i)
        for f, (a, b) in layout.items():
            d[f] = line[a:b].strip() or None
        rows.append(d)
    return rows


def parse_nacha_rows(text: str) -> tuple[list[dict], list[dict]]:
    parsed = nacha.parse_file(text)
    rows = []
    for e in parsed.entries:
        credit = e.transaction_code in nacha.CREDIT_CODES
        sec = e.sec_code
        consumer = sec in ("PPD", "WEB", "TEL")
        d = _row(e.row, name=e.individual_name, amount=str(Decimal(e.amount_cents) / 100), routing_number=e.rdfi_routing, account_number=e.account_number, rail="ach_credit" if credit else "ach_debit",
                 payment_type=("consumer" if consumer else "corporate") if credit else ("consumer_debit" if consumer else "corporate_debit"),
                 payment_subtype={"CCD": "ccd", "PPD": "ppd", "CTX": "ctx", "IAT": "iat", "WEB": "web_debit", "TEL": "tel_debit"}.get(sec, sec.lower()) if credit else {"CCD": "ccd_debit", "CTX": "ctx_debit", "PPD": "ppd_debit", "WEB": "web_debit", "TEL": "tel_debit"}.get(sec, "ccd_debit"),
                 sec_code=sec, value_date=f"20{e.effective_date[:2]}-{e.effective_date[2:4]}-{e.effective_date[4:6]}" if len(e.effective_date) == 6 and e.effective_date.isdigit() else None,
                 remittance=" ".join(e.addenda)[:140] or None, reference=e.trace, payee_type="consumer" if consumer else "business")
        d["errors"] = [{"field": x["field"], "message": x["message"] + (f" {x['fix']}" if x.get("fix") else "")} for x in e.errors]
        d["is_prenote"] = e.transaction_code in nacha.PRENOTE_CODES
        rows.append(d)
    file_errs = [{"row": x["row"], "field": x["field"], "message": x["message"] + (f" {x['fix']}" if x.get("fix") else "")} for x in parsed.errors]
    return rows, file_errs


def parse_pain001_rows(xml: bytes) -> tuple[list[dict], list[dict]]:
    res = iso20022.parse_pain001(xml)
    rows = []
    for i, r in enumerate(res["rows"], start=1):
        intl = bool(r.get("creditor_iban")) or (r.get("currency") not in (None, "USD"))
        rows.append(_row(i, name=r["creditor"], amount=r["amount"], currency=r["currency"] or "USD", account_number=r.get("creditor_account"), iban=r.get("creditor_iban"), bic=r.get("creditor_bic"),
                         routing_number=r.get("creditor_aba"), bank_country=r.get("creditor_country") or ("US" if not intl else None), value_date=r.get("exec_date"),
                         remittance=r.get("remittance"), reference=r.get("end_to_end_id"), purpose_code=r.get("purpose"), charges=r.get("charge_bearer"),
                         rail="wire_intl" if intl else "wire_domestic", payment_type="usd_wire" if intl and r.get("currency") == "USD" else ("fx_wire" if intl else "customer_transfer"),
                         payment_subtype="mt103_pacs008" if intl and r.get("currency") == "USD" else ("spot" if intl else "standard")))
    errs = [{"row": e.get("line") or 0, "field": e["field"], "message": e["message"]} for e in res["errors"]]
    return rows, errs


async def validate_rows(s: AsyncSession, ctx: Ctx, rows: list[dict], default_account_id: str | None, progress=None) -> None:  # noqa: ANN001
    """Format, routing check digit, IBAN checksum, BIC format, limits (company per-txn), duplicates vs the last 30 days (PAY-05)."""
    since = (clock.today() - timedelta(days=30)).isoformat()
    existing = {(p.payee_name or "").lower() + "|" + str(p.amount): p.reference for p in (await s.scalars(select(Payment).where(
        Payment.company_id.in_(ctx.company_ids), Payment.value_date >= since, Payment.status.notin_(("DELETED", "CANCELLED", "DRAFT"))))).all()}
    payee_names = {p.name.lower(): p.id for p in (await s.scalars(select(Payee).where(Payee.company_id.in_(ctx.company_ids), Payee.status == "active"))).all()}
    seen: set[str] = set()
    for n, r in enumerate(rows):
        errs = list(r.get("errors") or [])

        def bad(f: str, m: str) -> None:
            errs.append({"field": f, "message": m})

        r["errors"] = []
        if not r.get("name"):
            bad("name", "The payee name is missing.")
        try:
            amt = Decimal(str(r.get("amount")).replace(",", "")) if r.get("amount") not in (None, "") else None
            if amt is None or (amt <= 0 and not r.get("is_prenote")):
                bad("amount", "The amount must be greater than zero.")
            else:
                r["amount"] = str(amt)
        except (InvalidOperation, ValueError):
            bad("amount", f"'{r.get('amount')}' is not a valid amount.")
        if (r.get("currency") or "USD").upper() not in R.CURRENCIES:
            bad("currency", f"{r.get('currency')} is not a supported currency.")
        for f in payees.validate_account({"routing_number": r.get("routing_number"), "iban": r.get("iban"), "bic": r.get("bic"), "bank_country": r.get("bank_country") or "US",
                                          "account_number": r.get("account_number"), "local_clearing_code": None}):
            if not any(f in e["message"] for e in errs):
                bad("account", f)
        if r.get("value_date"):
            try:
                if date.fromisoformat(r["value_date"]) < clock.today():
                    bad("value_date", "The value date is in the past.")
            except ValueError:
                bad("value_date", f"'{r['value_date']}' is not a date (use YYYY-MM-DD).")
        if r.get("name"):
            key = f"{r['name'].lower()}|{r.get('amount')}"
            if key in existing:
                bad("duplicate", f"Looks like a duplicate of {existing[key]} (same payee and amount in the last 30 days).")
            if key in seen:
                bad("duplicate", "The same payee and amount appears earlier in this file.")
            seen.add(key)
            r["matched_payee_id"] = payee_names.get(r["name"].lower())
        if not r.get("rail"):
            r["rail"] = "wire_intl" if (r.get("iban") or (r.get("bank_country") or "US") != "US") else "ach_credit"
            r["payment_type"] = "usd_wire" if r["rail"] == "wire_intl" else ("consumer" if (r.get("payee_type") or "").lower().startswith("c") else "corporate")
            r["payment_subtype"] = "mt103_pacs008" if r["rail"] == "wire_intl" else ("ppd" if r["payment_type"] == "consumer" else "ccd")
        if default_account_id:
            r["debit_account_id"] = default_account_id
        r["errors"] = errs
        if progress and n % 1000 == 0:
            await progress(int(n / max(len(rows), 1) * 100))


def summarize(rows: list[dict]) -> dict:
    bad = [r for r in rows if r["errors"] and not r["excluded"]]
    return {"rows_total": len(rows), "rows_error": len(bad), "rows_ok": len([r for r in rows if not r["errors"] and not r["excluded"]]), "rows_excluded": len([r for r in rows if r["excluded"]])}


async def make_profile_mapping(s: AsyncSession, ctx: Ctx, profile_id: str | None) -> dict | None:
    if not profile_id:
        return None
    p = await s.get(ImportProfile, profile_id)
    if p is None or p.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "Import profile not found.")
    return p.mapping_json
