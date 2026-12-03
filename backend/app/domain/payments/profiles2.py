"""Import and export profile designer (SPEC_ENHANCEMENTS NOTE-23..28) and import history (NOTE-08, NOTE-27).
A profile maps columns of a sample file to target fields, with defaults and simple transforms. Running it validates every row on its own: partial mode keeps the good rows,
all-or-nothing rejects the file. Failed rows come back in the original format so they can be fixed and uploaded again."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, get_scoped, require
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import uuid7
from app.domain.payments import imports
from app.models.accounts import Account
from app.models.enh18 import ImportRun, ProfileV2
from app.models.ops import CheckIssue
from app.models.payments import Payee

router = APIRouter(tags=["profiles"])

# profile type -> (label, formats, target fields as (name, required))
TYPES: dict[str, dict] = {
    "wire_standard": {"label": "Wire import, standard (free-form)", "formats": ["delimited", "fixed", "excel", "pain001"], "fields": [("name", 1), ("amount", 1), ("currency", 0), ("account_number", 0), ("iban", 0), ("bic", 0),
                                                                                                                          ("bank_name", 0), ("bank_country", 0), ("value_date", 0), ("remittance", 0), ("charges", 0), ("purpose_code", 0)]},
    "wire_repetitive": {"label": "Wire import, repetitive (template code)", "formats": ["delimited", "fixed", "excel"], "fields": [("template_code", 1), ("amount", 1), ("value_date", 0)]},
    "wire_nonrepetitive": {"label": "Wire import, non-repetitive", "formats": ["delimited", "fixed", "excel"], "fields": [("name", 1), ("amount", 1), ("currency", 0), ("account_number", 1), ("bic", 0), ("bank_name", 0), ("value_date", 0)]},
    "ach_nacha": {"label": "ACH import, NACHA", "formats": ["nacha"], "fields": []},
    "ach_user": {"label": "ACH import, user-defined", "formats": ["delimited", "fixed", "excel"], "fields": [("name", 1), ("amount", 1), ("routing_number", 1), ("account_number", 1), ("account_type", 0),
                                                                                                          ("sec_code", 0), ("value_date", 0), ("remittance", 0), ("reference", 0)]},
    "transfer": {"label": "Transfer import", "formats": ["delimited", "fixed", "excel"], "fields": [("from_account", 1), ("to_account", 1), ("amount", 1), ("memo", 0), ("value_date", 0)]},
    "positive_pay_issue": {"label": "Positive pay issue import", "formats": ["delimited", "fixed", "excel"], "fields": [("account", 1), ("check_number", 1), ("amount", 1), ("issue_date", 1), ("payee_name", 0), ("void", 0)]},
    "recipient": {"label": "Recipient import", "formats": ["delimited", "excel"], "fields": [("code", 1), ("name", 1), ("type", 0), ("routing_number", 0), ("account_number", 0), ("account_type", 0), ("email", 0), ("country", 0)]},
    "stop_payment": {"label": "Stop payment import", "formats": ["delimited", "excel"], "fields": [("account", 1), ("check_number", 1), ("amount", 0), ("payee", 0), ("issue_date", 0), ("reason_code", 0)]},
}
EXPORT_SOURCES = ("transactions", "balances", "payments", "recipients", "issues", "stops", "transfers")
DATE_FORMATS = {"YYYY-MM-DD": "%Y-%m-%d", "MM/DD/YYYY": "%m/%d/%Y", "DD/MM/YYYY": "%d/%m/%Y", "YYYYMMDD": "%Y%m%d", "MMDDYY": "%m%d%y"}


# ---- reading files ---------------------------------------------------------------------------------------------------------------
def _decode(data: bytes, enc: str) -> str:
    try:
        return data.decode(enc or "utf-8-sig")
    except (UnicodeDecodeError, LookupError) as e:
        raise AppError("VALIDATION_ERROR", f"The file could not be read as {enc}. Check the encoding in the profile.") from e


def read_rows(data: bytes, fmt: str, st: dict) -> tuple[list[str], list[tuple[int, list[str], str]]]:
    """Returns (header names, [(line number, cells, raw text)]). Header rows and trailer rows are skipped as the profile says."""
    skip_head, skip_tail = int(st.get("header_rows", 0)), int(st.get("trailer_rows", 0))
    if fmt == "excel":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        raw = [[("" if c is None else str(c)) for c in row] for row in wb.active.iter_rows(values_only=True)]
        texts = [",".join(r) for r in raw]
    else:
        text = _decode(data, st.get("encoding", "utf-8-sig"))
        lines = [ln for ln in text.splitlines() if ln.strip() != ""]
        texts = lines
        if fmt == "fixed":
            widths = st.get("widths") or []
            if not widths:
                raise AppError("VALIDATION_ERROR", "Give the field widths for a fixed width profile.")
            raw = []
            for ln in lines:
                pos, cells = 0, []
                for w in widths:
                    cells.append(ln[pos:pos + int(w)].strip())
                    pos += int(w)
                raw.append(cells)
        else:
            delim = st.get("delimiter", ",") or ","
            q = st.get("qualifier", '"') or '"'
            raw = [next(csv.reader([ln], delimiter=delim, quotechar=q)) if ln else [] for ln in lines]
    header = raw[0] if skip_head and raw else [f"col{i + 1}" for i in range(len(raw[0]) if raw else 0)]
    body = list(range(skip_head, len(raw) - skip_tail if skip_tail else len(raw)))
    return [h.strip() for h in header], [(i + 1, [c.strip() for c in raw[i]], texts[i]) for i in body]


# ---- transforms and mapping ----------------------------------------------------------------------------------------------------------
def apply_transform(value: str, t: str, st: dict) -> str:
    name, _, arg = t.partition(":")
    if name == "trim":
        return value.strip()
    if name == "upper":
        return value.upper()
    if name == "lower":
        return value.lower()
    if name == "pad_left":
        n, _, ch = arg.partition(":")
        return value.rjust(int(n), (ch or "0")[0])
    if name == "split_first":
        return value.split(" ", 1)[0]
    if name == "split_last":
        return value.split(" ", 1)[1] if " " in value else ""
    if name == "date":  # reformat from the profile's date format (or the given one) to ISO
        fmt = DATE_FORMATS.get(arg) or DATE_FORMATS.get(st.get("date_format", "YYYY-MM-DD"), "%Y-%m-%d")
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError as e:
            raise ValueError(f"'{value}' is not a date in the format {arg or st.get('date_format', 'YYYY-MM-DD')}.") from e
    if name == "digits":
        return re.sub(r"\D", "", value)
    raise ValueError(f"Unknown transform '{name}'.")


def parse_amount(v: str, st: dict) -> Decimal:
    s = v.replace(",", "").replace("$", "").strip()
    if st.get("amount_format") == "implied2" and re.fullmatch(r"-?\d+", s):
        return (Decimal(s) / 100).quantize(Decimal("0.01"))
    return Decimal(s)


def map_row(cells: list[str], header: list[str], mapping: dict, st: dict, fields: list[tuple[str, int]]) -> tuple[dict, list[dict]]:
    out: dict[str, Any] = {}
    errs: list[dict] = []
    for fname, required in fields:
        m = mapping.get(fname) or {}
        col = m.get("column")
        val = ""
        if col not in (None, "", "__ignore__"):
            idx = col if isinstance(col, int) else (header.index(col) if col in header else None)
            if idx is not None and idx < len(cells):
                val = cells[idx]
        if val == "" and m.get("default") not in (None, ""):
            val = str(m["default"])
        try:
            for t in m.get("transforms", []):
                val = apply_transform(val, t, st)
        except ValueError as e:
            errs.append({"field": fname, "reason": str(e)})
            continue
        if val == "":
            if required:
                errs.append({"field": fname, "reason": "A value is required."})
            continue
        if fname in ("amount",):
            try:
                d = parse_amount(val, st)
            except InvalidOperation:
                errs.append({"field": fname, "reason": f"'{val}' is not an amount."})
                continue
            if d <= 0:
                errs.append({"field": fname, "reason": "The amount must be above zero."})
                continue
            out[fname] = d
        elif fname in ("value_date", "issue_date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
            errs.append({"field": fname, "reason": f"'{val}' is not a date. Add a date transform or fix the profile's date format."})
        else:
            out[fname] = val
    return out, errs


async def _row_checks(db: AsyncSession, ctx: Ctx, ptype: str, row: dict) -> list[dict]:
    """Checks against live data for the types we can apply."""
    errs = []
    if ptype in ("transfer",):
        for side in ("from_account", "to_account"):
            if row.get(side) and await _find_account(db, ctx, row[side]) is None:
                errs.append({"field": side, "reason": f"No account matches '{row[side]}'."})
        if row.get("from_account") and row.get("from_account") == row.get("to_account"):
            errs.append({"field": "to_account", "reason": "From and to accounts must differ."})
    elif ptype in ("positive_pay_issue", "stop_payment") and row.get("account") and await _find_account(db, ctx, row["account"]) is None:
        errs.append({"field": "account", "reason": f"No account matches '{row['account']}'."})
    return errs


async def _find_account(db: AsyncSession, ctx: Ctx, key: str) -> Account | None:
    from app.core import security
    a = await db.get(Account, key)
    if a is not None and a.company_id in ctx.company_ids:
        return a
    rows = (await db.scalars(select(Account).where(Account.company_id.in_(ctx.company_ids), or_(Account.nickname == key, Account.account_number_last4 == key[-4:])))).all()
    for r in rows:
        if r.nickname == key or (r.account_number_enc and security.decrypt(r.account_number_enc) == key):
            return r
    return None


# ---- profile CRUD ---------------------------------------------------------------------------------------------------------------------
class ProfileIn(BaseModel):
    kind: str = Field(default="import", pattern="^(import|export)$")
    profile_type: str
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=240)
    visibility: str = Field(default="private", pattern="^(public|private)$")
    format: str = "delimited"
    settings: dict = Field(default_factory=dict)
    mapping: dict = Field(default_factory=dict)
    validation_mode: str = Field(default="partial", pattern="^(partial|all_or_nothing)$")
    is_default: bool = False


def _validate_profile(b: ProfileIn) -> None:
    if b.kind == "import":
        t = TYPES.get(b.profile_type)
        if t is None:
            raise AppError("VALIDATION_ERROR", f"Profile type must be one of {', '.join(TYPES)}.")
        if b.format not in t["formats"]:
            raise AppError("VALIDATION_ERROR", f"{t['label']} supports: {', '.join(t['formats'])}.")
        missing = [f for f, req in t["fields"] if req and not (b.mapping.get(f) or {}).get("column") and not (b.mapping.get(f) or {}).get("default") and b.format != "nacha"]
        if missing:
            raise AppError("VALIDATION_ERROR", f"Map a column (or a default) for: {', '.join(missing)}.")
        if b.format == "fixed" and not b.settings.get("widths"):
            raise AppError("VALIDATION_ERROR", "Give the field widths for a fixed width profile.")
    else:
        if b.profile_type not in EXPORT_SOURCES:
            raise AppError("VALIDATION_ERROR", f"Export source must be one of {', '.join(EXPORT_SOURCES)}.")
        if not b.mapping.get("columns"):
            raise AppError("VALIDATION_ERROR", "Choose at least one column to export.")
    if b.settings.get("date_format") and b.settings["date_format"] not in DATE_FORMATS:
        raise AppError("VALIDATION_ERROR", f"Date format must be one of {', '.join(DATE_FORMATS)}.")


def _visible(q, ctx: Ctx):  # noqa: ANN001, ANN202
    return q.where(ProfileV2.company_id.in_(ctx.company_ids), or_(ProfileV2.visibility == "public", ProfileV2.owner_id == ctx.user_id))


SYSTEM_NACHA = {"id": "system-nacha", "kind": "import", "profile_type": "ach_nacha", "name": "NACHA standard", "visibility": "public", "format": "nacha", "is_default": True, "system": True,
                "description": "The standard NACHA file. Cannot be deleted.", "settings_json": {"strictness": "strict"}, "validation_mode": "partial"}


@router.get("/import-profile-types")
async def types(ctx: Ctx = Depends(require("payments.import"))):
    return {"types": [{"type": k, "label": v["label"], "formats": v["formats"], "fields": [{"name": f, "required": bool(r)} for f, r in v["fields"]]} for k, v in TYPES.items()],
            "export_sources": EXPORT_SOURCES, "date_formats": list(DATE_FORMATS), "transforms": ["trim", "upper", "lower", "pad_left:N:char", "split_first", "split_last", "date:FORMAT", "digits"]}


@router.post("/profiles")
async def create_profile(body: ProfileIn, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    _validate_profile(body)
    if body.profile_type == "ach_nacha" and body.kind == "import":
        s = body.settings
        if not isinstance(s, dict):
            raise AppError("VALIDATION_ERROR", "Settings must be an object.")
    if await db.scalar(select(ProfileV2.id).where(ProfileV2.company_id == ctx.company_id, ProfileV2.kind == body.kind, ProfileV2.name == body.name, ProfileV2.owner_id == ctx.user_id)):
        raise AppError("CONFLICT", "You already have a profile with this name.")
    p = ProfileV2(id=uuid7(), company_id=ctx.company_id, kind=body.kind, profile_type=body.profile_type, name=body.name, description=body.description, visibility=body.visibility,
                  owner_id=ctx.user_id, format=body.format, settings_json=body.settings, mapping_json=body.mapping, validation_mode=body.validation_mode, is_default=False, created_by=ctx.user_id)
    db.add(p)
    await audit(db, ctx, "profile.created", "profile", p.id, after={"name": p.name, "type": p.profile_type, "visibility": p.visibility})
    return to_dict(p)


@router.get("/profiles")
async def list_profiles(kind: str = "import", profile_type: str | None = None, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Default first (NOTE-26), then the user's own, then public profiles."""
    q = _visible(select(ProfileV2).where(ProfileV2.kind == kind), ctx)
    if profile_type:
        q = q.where(ProfileV2.profile_type == profile_type)
    rows = (await db.scalars(q.order_by(ProfileV2.name))).all()
    rows = sorted(rows, key=lambda r: (r.owner_id != ctx.user_id, r.name))
    items = [to_dict(r) for r in rows]
    if kind == "import" and profile_type in (None, "ach_nacha"):
        items.insert(0, SYSTEM_NACHA)
    return {"items": items}


@router.put("/profiles/{pid}")
async def update_profile(pid: str, body: ProfileIn, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await get_scoped(db, ctx, ProfileV2, pid)
    if p.owner_id != ctx.user_id and not ctx.has("payments.admin"):
        raise AppError("FORBIDDEN", "Only the owner can change this profile.")
    _validate_profile(body)
    p.name, p.description, p.visibility, p.format, p.settings_json, p.mapping_json, p.validation_mode = body.name, body.description, body.visibility, body.format, body.settings, body.mapping, body.validation_mode
    await audit(db, ctx, "profile.updated", "profile", p.id)
    return to_dict(p)


@router.delete("/profiles/{pid}")
async def delete_profile(pid: str, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    if pid == "system-nacha":
        raise AppError("FORBIDDEN", "The NACHA standard profile cannot be deleted.")
    p = await get_scoped(db, ctx, ProfileV2, pid)
    if p.owner_id != ctx.user_id and not ctx.has("payments.admin"):
        raise AppError("FORBIDDEN", "Only the owner can delete this profile.")
    await db.delete(p)
    await audit(db, ctx, "profile.deleted", "profile", pid)
    return {"ok": True}


# ---- designer: analyse a sample, preview ---------------------------------------------------------------------------------------------------------
@router.post("/profiles/analyze")
async def analyze(file: UploadFile = File(...), format: str = Form("delimited"), delimiter: str = Form(","), qualifier: str = Form('"'), header_rows: int = Form(1), trailer_rows: int = Form(0),
                  encoding: str = Form("utf-8-sig"), widths: str = Form(""), profile_type: str = Form("wire_standard"), ctx: Ctx = Depends(require("payments.import"))):
    """NOTE-24: upload a sample; the parsed columns come back with sample values and a suggested target for each."""
    st = {"delimiter": delimiter, "qualifier": qualifier, "header_rows": header_rows, "trailer_rows": trailer_rows, "encoding": encoding, "widths": [int(w) for w in widths.split(",") if w.strip()]}
    header, rows = read_rows(await file.read(), format, st)
    if not rows:
        raise AppError("VALIDATION_ERROR", "The sample has no data rows after skipping the header and trailer rows.")
    sug = imports.auto_mapping(header)
    fields = [f for f, _ in TYPES.get(profile_type, {"fields": []})["fields"]]
    cols = [{"index": i, "name": h, "samples": [r[1][i] for r in rows[:3] if i < len(r[1])], "suggested": next((f for f, c in sug.items() if c == h and f in fields), None)} for i, h in enumerate(header)]
    return {"columns": cols, "rows": len(rows), "target_fields": [{"name": f, "required": bool(r)} for f, r in TYPES.get(profile_type, {"fields": []})["fields"]]}


async def _run_rows(db: AsyncSession, ctx: Ctx, prof: dict, data: bytes) -> dict:
    ptype, fmt, st, mapping = prof["profile_type"], prof["format"], prof["settings"], prof["mapping"]
    fields = TYPES[ptype]["fields"]
    header, rows = read_rows(data, fmt, st)
    good, bad = [], []
    total = Decimal(0)
    for line, cells, raw in rows:
        row, errs = map_row(cells, header, mapping, st, fields)
        if not errs:
            errs = await _row_checks(db, ctx, ptype, row)
        if row.get("amount"):
            total += row["amount"]
        if errs:
            bad.append({"line": line, "raw": raw, "errors": errs})
        else:
            good.append({"line": line, **{k: (format(v, "f") if isinstance(v, Decimal) else v) for k, v in row.items()}})
    return {"header": header, "good": good, "bad": bad, "total": total, "rows": len(rows)}


def _failed_text(bad: list[dict], header: list[str], fmt: str, st: dict) -> str:
    keep = [b["raw"] for b in bad]
    if fmt in ("delimited", "fixed") and int(st.get("header_rows", 0)):
        keep.insert(0, (st.get("delimiter", ",") or ",").join(header) if fmt == "delimited" else "")
    return "\n".join(x for x in keep if x != "")


async def _profile_dict(db: AsyncSession, ctx: Ctx, pid: str) -> dict:
    if pid == "system-nacha":
        return {**SYSTEM_NACHA, "settings": {}, "mapping": {}, "owner_id": None}
    p = await get_scoped(db, ctx, ProfileV2, pid)
    if p.visibility == "private" and p.owner_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Profile not found.")
    return {"id": p.id, "kind": p.kind, "profile_type": p.profile_type, "name": p.name, "format": p.format, "settings": p.settings_json, "mapping": p.mapping_json, "validation_mode": p.validation_mode}


@router.post("/profiles/{pid}/preview")
async def preview(pid: str, file: UploadFile = File(...), ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Live preview: the first 20 rows as they would be imported, with errors highlighted."""
    prof = await _profile_dict(db, ctx, pid)
    if prof["profile_type"] == "ach_nacha":
        raise AppError("VALIDATION_ERROR", "NACHA files are previewed through the payment import screen.")
    res = await _run_rows(db, ctx, prof, await file.read())
    return {"rows": res["rows"], "ok": res["good"][:20], "errors": res["bad"][:20], "ok_count": len(res["good"]), "error_count": len(res["bad"])}


@router.post("/profiles/{pid}/run")
async def run(pid: str, file: UploadFile = File(...), apply: bool = Form(True), ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-27: partial import keeps only the valid rows; all-or-nothing rejects the whole file. Failed rows come back in the original format."""
    prof = await _profile_dict(db, ctx, pid)
    if prof["profile_type"] == "ach_nacha":
        raise AppError("VALIDATION_ERROR", "Use the payment import screen for NACHA files.")
    data = await file.read()
    res = await _run_rows(db, ctx, prof, data)
    good, bad = res["good"], res["bad"]
    mode = prof["validation_mode"]
    created: list[str] = []
    status = "validated"
    if apply:
        if bad and mode == "all_or_nothing":
            status, good = "rejected", []
        else:
            created = await _apply(db, ctx, prof["profile_type"], good)
            status = "partial" if bad else "imported"
    accepted_amount = sum((Decimal(g["amount"]) for g in good if g.get("amount")), Decimal(0)) if status != "rejected" else Decimal(0)
    failed = _failed_text(bad, res["header"], prof["format"], prof["settings"])
    run_row = ImportRun(id=uuid7(), company_id=ctx.company_id, profile_id=None if pid == "system-nacha" else pid, profile_name=prof["name"], profile_type=prof["profile_type"], file_name=(file.filename or "upload")[:160],
                        uploaded_by=ctx.user_id, records_total=res["rows"], accepted=len(good) if apply or status == "validated" else 0, rejected=len(bad) if status != "rejected" else res["rows"],
                        total_amount=res["total"], accepted_amount=accepted_amount, status=status, errors_json=bad[:200], failed_text=failed or None, created_ids_json=created, created_by=ctx.user_id)
    db.add(run_row)
    await audit(db, ctx, "profile.run", "import_run", run_row.id, after={"profile": prof["name"], "accepted": run_row.accepted, "rejected": run_row.rejected, "status": status})
    return {"run_id": run_row.id, "status": status, "records": res["rows"], "accepted": run_row.accepted, "rejected": run_row.rejected, "total_amount": format(res["total"], "f"),
            "accepted_amount": format(accepted_amount, "f"), "failed_rows": bad[:200], "created": created}


async def _apply(db: AsyncSession, ctx: Ctx, ptype: str, rows: list[dict]) -> list[str]:
    """Creates records for the types that have a direct target. Wire and ACH rows are handed on to the payment import screen with the same mapping, so this returns nothing for them."""
    ids: list[str] = []
    if ptype == "positive_pay_issue":
        for r in rows:
            a = await _find_account(db, ctx, r["account"])
            ci = CheckIssue(id=uuid7(), company_id=a.company_id, account_id=a.id, check_number=r["check_number"], amount=Decimal(r["amount"]), issue_date=r["issue_date"], payee_name=r.get("payee_name"),
                            void=(r.get("void", "").lower() in ("y", "yes", "true", "1", "void")), status="outstanding", source="file", created_by=ctx.user_id)
            if ci.void:
                ci.status = "void"
            db.add(ci)
            ids.append(ci.id)
    elif ptype == "transfer":
        from fastapi import Request  # noqa: F401
        from app.domain.payments import service as svc
        from app.domain.payments.templates_router import TransferIn, transfer_body
        for r in rows:
            d, c = await _find_account(db, ctx, r["from_account"]), await _find_account(db, ctx, r["to_account"])
            t = TransferIn(kind="internal", debit_account_id=d.id, credit_account_id=c.id, amount=r["amount"], remittance_text=r.get("memo"), value_date=date.fromisoformat(r["value_date"]) if r.get("value_date") else None)
            p, _ = await svc.create(db, ctx, {**transfer_body(t, d.currency, c.currency), "entry_mode": "import"})
            ids.append(p.id)
    elif ptype == "recipient":
        for r in rows:
            p = Payee(id=uuid7(), company_id=ctx.company_id, name=r["name"], type="consumer" if r.get("type") == "individual" else "business", email=r.get("email"), country=(r.get("country") or "US")[:2].upper(),
                      code=r["code"], status="pending_approval", created_by=ctx.user_id)
            db.add(p)
            ids.append(p.id)
    return ids


@router.get("/import-history")
async def history(profile_type: str | None = None, limit: int = Query(100, le=500), ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """NOTE-08: every import file, whatever its type."""
    q = select(ImportRun).where(ImportRun.company_id.in_(ctx.company_ids)).order_by(ImportRun.created_at.desc()).limit(limit)
    if profile_type:
        q = q.where(ImportRun.profile_type == profile_type)
    return {"items": [{**to_dict(r, exclude={"errors_json", "failed_text"}), "has_errors": bool(r.failed_text)} for r in (await db.scalars(q)).all()]}


@router.get("/import-history/{rid}/errors")
async def errors_file(rid: str, ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await get_scoped(db, ctx, ImportRun, rid)
    if not r.failed_text:
        raise AppError("NOT_FOUND", "This import had no failed records.")
    return Response(r.failed_text, media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="failed-{r.file_name}"'})


_ = Any


# ---- export profiles (NOTE-28) ------------------------------------------------------------------------------------------------------------------
EXPORT_COLUMNS: dict[str, list[str]] = {
    "transactions": ["posted_date", "account_id", "dc", "amount", "currency", "bai_type_code", "description", "bank_ref", "customer_ref"],
    "balances": ["account_id", "currency", "current_ledger", "current_available", "as_of"],
    "payments": ["reference", "rail", "payment_type", "status", "amount", "currency", "value_date", "payee_name", "debit_account_id"],
    "recipients": ["code", "name", "type", "status", "country", "email"],
    "issues": ["account_id", "check_number", "amount", "issue_date", "payee_name", "status"],
    "stops": ["account_id", "check_from", "check_to", "amount", "status", "expires_at", "reason"],
    "transfers": ["reference", "status", "amount", "currency", "value_date", "debit_account_id", "credit_account_id"],
}


async def _export_rows(db: AsyncSession, ctx: Ctx, source: str, limit: int) -> list[dict]:
    from app.models.accounts import AccountBalance, Transaction
    from app.models.ops import StopPayment
    from app.models.payments import Payment
    model, where = {"transactions": (Transaction, [Transaction.company_id.in_(ctx.company_ids)]), "payments": (Payment, [Payment.company_id.in_(ctx.company_ids)]),
                    "issues": (CheckIssue, [CheckIssue.company_id.in_(ctx.company_ids)]), "stops": (StopPayment, [StopPayment.company_id.in_(ctx.company_ids)]),
                    "recipients": (Payee, [Payee.company_id.in_(ctx.company_ids)]), "transfers": (Payment, [Payment.company_id.in_(ctx.company_ids), Payment.rail == "book"]),
                    "balances": (AccountBalance, [AccountBalance.account_id.in_(select(Account.id).where(Account.company_id.in_(ctx.company_ids)))])}[source]
    rows = (await db.scalars(select(model).where(*where).limit(limit))).all()
    return [to_dict(r) for r in rows]


def _fmt_value(v: Any, st: dict) -> str:
    if v is None:
        return ""
    s = str(v)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) and st.get("date_format") in DATE_FORMATS:
        return datetime.strptime(s, "%Y-%m-%d").strftime(DATE_FORMATS[st["date_format"]])
    if st.get("amount_format") == "implied2" and re.fullmatch(r"-?\d+\.\d+", s):  # amounts arrive as plain decimals (trailing zeros dropped)
        return str(int((Decimal(s) * 100).to_integral_value()))
    return s


@router.post("/profiles/{pid}/export")
async def run_export(pid: str, limit: int = Query(5000, le=50000), ctx: Ctx = Depends(require("payments.import")), db: AsyncSession = Depends(get_db, scope="function")):
    """Builds the file an export profile describes: chosen columns in order, headers, delimited or fixed width, date and amount formats, file name pattern."""
    p = await get_scoped(db, ctx, ProfileV2, pid)
    if p.kind != "export" or (p.visibility == "private" and p.owner_id != ctx.user_id):
        raise AppError("NOT_FOUND", "Export profile not found.")
    st, cols = p.settings_json, p.mapping_json.get("columns", [])
    allowed = EXPORT_COLUMNS[p.profile_type]
    bad = [c for c in cols if (c["field"] if isinstance(c, dict) else c) not in allowed]
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown column: {bad[0]}.")
    names = [c["field"] if isinstance(c, dict) else c for c in cols]
    heads = [(c.get("header") if isinstance(c, dict) else None) or n for c, n in zip(cols, names)]
    rows = await _export_rows(db, ctx, p.profile_type, limit)
    if p.format == "fixed":
        widths = [int(c.get("width", 20)) if isinstance(c, dict) else 20 for c in cols]
        lines = ["".join(h.ljust(w)[:w] for h, w in zip(heads, widths))] if st.get("headers", True) else []
        lines += ["".join(_fmt_value(r.get(n), st).ljust(w)[:w] for n, w in zip(names, widths)) for r in rows]
        text = "\n".join(lines) + "\n"
    else:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=st.get("delimiter", ",") or ",", quotechar=st.get("qualifier", '"') or '"')
        if st.get("headers", True):
            w.writerow(heads)
        for r in rows:
            w.writerow([_fmt_value(r.get(n), st) for n in names])
        text = buf.getvalue()
    name = (st.get("file_name") or "{source}_{date}.csv").replace("{source}", p.profile_type).replace("{date}", date.today().strftime("%Y%m%d"))
    await audit(db, ctx, "profile.export", "profile", p.id, after={"rows": len(rows)})
    return Response(text, media_type="text/plain", headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Row-Count": str(len(rows))})
