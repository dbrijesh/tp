"""NACHA file generation and parsing (PAY-04, PAY-05, PAY-13, PAY-14). 94-character fixed-width records, blocked by 10.
Covers CCD, CCD+, CTX, PPD, PPD+, WEB, TEL, IAT (simplified), TXP (tax) and DED (child support) addenda."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from app.formats.validators import aba_valid

# transaction codes
TC = {"22": "Checking credit", "23": "Checking credit prenote", "24": "Checking credit zero-dollar", "27": "Checking debit", "28": "Checking debit prenote",
      "29": "Checking debit zero-dollar", "32": "Savings credit", "33": "Savings credit prenote", "37": "Savings debit", "38": "Savings debit prenote"}
RETURN_TC = {"21", "26", "31", "36", "41", "46", "51", "56"}  # return / NOC entries from the RDFI (FI-034); not valid in files a client uploads
CREDIT_CODES = {"22", "23", "24", "32", "33", "34"}
DEBIT_CODES = {"27", "28", "29", "37", "38", "39"}
PRENOTE_CODES = {"23", "28", "33", "38"}
SEC_RULES = {"PPD": {"consumer": True}, "WEB": {"consumer": True, "debit_only": True}, "TEL": {"consumer": True, "debit_only": True}, "CCD": {}, "CTX": {}, "IAT": {}}
W = 94


def _a(s: str, n: int) -> str:
    return (s or "").upper()[:n].ljust(n)


def _num(v: int, n: int) -> str:
    return str(v).rjust(n, "0")[-n:]


def routing8(aba: str) -> str:
    return aba[:8]


@dataclass
class AchEntry:
    transaction_code: str
    rdfi_routing: str          # 9 digits
    account_number: str
    amount_cents: int
    individual_id: str = ""
    individual_name: str = ""
    discretionary: str = ""
    addenda: list[str] = field(default_factory=list)
    trace: str = ""
    reference: str | None = None  # portal payment reference for return matching

    @property
    def is_credit(self) -> bool:
        return self.transaction_code in CREDIT_CODES


@dataclass
class AchBatch:
    company_name: str
    company_id: str
    sec_code: str
    entry_description: str
    effective_date: date
    odfi_id: str               # 8 digits (routing without check digit)
    batch_number: int = 1
    service_class: str = "200"  # 200 mixed, 220 credits, 225 debits
    company_discretionary: str = ""
    descriptive_date: str = ""
    entries: list[AchEntry] = field(default_factory=list)
    same_day: bool = False


def _batch_header(b: AchBatch) -> str:
    desc_date = b.descriptive_date or ""
    return ("5" + b.service_class + _a(b.company_name, 16) + _a(b.company_discretionary, 20) + _a(b.company_id, 10) + _a(b.sec_code.replace("+", ""), 3) + _a(b.entry_description, 10)
            + _a(desc_date, 6) + b.effective_date.strftime("%y%m%d") + "   " + "1" + b.odfi_id[:8] + _num(b.batch_number, 7))


def _entry(e: AchEntry, odfi_id: str, seq: int, has_addenda: bool, sec: str) -> str:
    trace = e.trace or (odfi_id + _num(seq, 7))
    name = _a(e.individual_name, 22)
    return ("6" + e.transaction_code + e.rdfi_routing[:9].ljust(9) + _a(e.account_number, 17) + _num(e.amount_cents, 10) + _a(e.individual_id, 15) + name
            + _a(e.discretionary, 2) + ("1" if has_addenda else "0") + trace)


def _addenda(text: str, seq: int, entry_seq: int) -> str:
    return "705" + _a(text, 80) + _num(seq, 4) + _num(entry_seq, 7)


def build_file(batches: list[AchBatch], immediate_destination: str, immediate_origin: str, destination_name: str, origin_name: str, file_id_modifier: str = "A",
               created: datetime | None = None) -> str:
    """Returns the complete NACHA file text (lines joined by \\n)."""
    created = created or datetime.now(timezone.utc)
    lines: list[str] = []
    lines.append("101" + (" " + immediate_destination).rjust(10)[-10:] + (" " + immediate_origin).rjust(10)[-10:] + created.strftime("%y%m%d") + created.strftime("%H%M")
                 + file_id_modifier + "094" + "10" + "1" + _a(destination_name, 23) + _a(origin_name, 23) + _a("", 8))
    entry_count = 0
    hash_total = 0
    tot_debit = tot_credit = 0
    batch_records = 0
    for bi, b in enumerate(batches, start=1):
        b.batch_number = b.batch_number or bi
        has_credit = any(e.is_credit for e in b.entries)
        has_debit = any(not e.is_credit for e in b.entries)
        b.service_class = "200" if has_credit and has_debit else "220" if has_credit else "225"
        lines.append(_batch_header(b))
        b_hash = b_deb = b_cred = 0
        b_entries = 0
        seq = 0
        for e in b.entries:
            seq += 1
            addenda = list(e.addenda)
            lines.append(_entry(e, b.odfi_id, seq, bool(addenda), b.sec_code))
            trace_no = (e.trace or (b.odfi_id + _num(seq, 7)))[-7:]
            for ai, a in enumerate(addenda, start=1):
                lines.append(_addenda(a, ai, int(trace_no)))
            b_entries += 1 + len(addenda)
            b_hash += int(e.rdfi_routing[:8])
            if e.is_credit:
                b_cred += e.amount_cents
            else:
                b_deb += e.amount_cents
        lines.append("8" + b.service_class + _num(b_entries, 6) + _num(b_hash, 10) + _num(b_deb, 12) + _num(b_cred, 12) + _a(b.company_id, 10) + _a("", 19) + _a("", 6)
                     + b.odfi_id[:8] + _num(b.batch_number, 7))
        entry_count += b_entries
        hash_total += b_hash
        tot_debit += b_deb
        tot_credit += b_cred
        batch_records += 1
    n_lines_before_control = len(lines) + 1
    blocks = -(-n_lines_before_control // 10)
    lines.append("9" + _num(batch_records, 6) + _num(blocks, 6) + _num(entry_count, 8) + _num(hash_total % 10**10, 10) + _num(tot_debit, 12) + _num(tot_credit, 12) + _a("", 39))
    while len(lines) % 10:
        lines.append("9" * W)
    return "\n".join(lines) + "\n"


# ---- addenda builders --------------------------------------------------------------------------------------------------
def txp_addenda(taxpayer_id: str, tax_type_code: str, period_end: date, amounts: list[tuple[str, int]]) -> str:
    """Tax payment addenda (CCD+ TXP): TXP*taxpayer id*tax type code*period (YYMMDD)*amount type*amount [...]\\ """
    parts = ["TXP", taxpayer_id, tax_type_code, period_end.strftime("%y%m%d")]
    for atype, cents in amounts:
        parts += [atype, str(cents)]
    return "*".join(parts) + "\\"


def ded_addenda(case_id: str, employee_name: str, ssn: str, pay_date: date, medical_support: bool, fips: str, terminated: bool) -> str:
    """Child support addenda (CCD+ DED): DED*case id*employee*SSN*pay date*medical support*FIPS*termination\\ (SSN carried masked in the UI)."""
    return "*".join(["DED", case_id, employee_name, ssn, pay_date.strftime("%y%m%d"), "Y" if medical_support else "N", fips, "Y" if terminated else "N"]) + "\\"


def ctx_addenda(invoices: list[tuple[str, int]]) -> list[str]:
    """CTX with ASC X12 820 style remittance lines (RMR segments)."""
    return [f"RMR*IV*{inv}**{cents}\\" for inv, cents in invoices]


def remit_addenda(text: str) -> str:
    return text[:80]


# ---- parsing / validation --------------------------------------------------------------------------------------------------
@dataclass
class ParsedEntry:
    row: int
    batch: int
    sec_code: str
    transaction_code: str
    rdfi_routing: str
    account_number: str
    amount_cents: int
    individual_name: str
    individual_id: str
    trace: str
    effective_date: str
    company_name: str
    company_id: str
    entry_description: str
    addenda: list[str]
    errors: list[dict]


@dataclass
class ParsedFile:
    entries: list[ParsedEntry]
    errors: list[dict]
    batches: int = 0
    total_debit_cents: int = 0
    total_credit_cents: int = 0


def _err(row: int, field_: str, msg: str, fix: str | None = None) -> dict:
    return {"row": row, "field": field_, "message": msg, "fix": fix}


def parse_file(text: str, allow_returns: bool = False) -> ParsedFile:  # noqa: C901
    """Parse and validate a NACHA file: record lengths, sequence, routing check digits, control totals, entry hash (PAY-05)."""
    out = ParsedFile([], [])
    raw_lines = [l.rstrip("\r\n") for l in text.splitlines() if l.strip()]
    if not raw_lines or not raw_lines[0].startswith("1"):
        out.errors.append(_err(1, "file header", "The first record must be a File Header (record type 1).", "Check you uploaded a NACHA file."))
        return out
    cur_batch: dict | None = None
    batch_no = 0
    last_entry: ParsedEntry | None = None
    file_entries = file_hash = file_deb = file_cred = 0
    seen_control = False
    for i, line in enumerate(raw_lines, start=1):
        if len(line) != W:
            out.errors.append(_err(i, "record", f"Record is {len(line)} characters long; NACHA records must be exactly 94.", "Pad or trim the line to 94 characters."))
            continue
        rt = line[0]
        if rt == "1":
            if i != 1:
                out.errors.append(_err(i, "file header", "Only one File Header is allowed."))
        elif rt == "5":
            batch_no += 1
            cur_batch = {"sec": line[50:53].strip(), "company_name": line[4:20].strip(), "company_id": line[40:50].strip(), "desc": line[53:63].strip(), "eff": line[69:75],
                         "entries": 0, "hash": 0, "deb": 0, "cred": 0, "odfi": line[79:87], "no": int(line[87:94] or 0)}
            if cur_batch["sec"] not in SEC_RULES:
                out.errors.append(_err(i, "standard entry class", f"SEC code '{cur_batch['sec']}' is not supported.", "Use CCD, CTX, PPD, WEB, TEL or IAT."))
            if not re.fullmatch(r"\d{6}", cur_batch["eff"]):
                out.errors.append(_err(i, "effective entry date", "Effective entry date must be YYMMDD."))
            out.batches += 1
        elif rt == "6":
            if cur_batch is None:
                out.errors.append(_err(i, "entry", "Entry detail found outside a batch."))
                continue
            tc, rdfi, acct, amt = line[1:3], line[3:12], line[12:29].strip(), line[29:39]
            errs: list[dict] = []
            if tc not in TC and not (allow_returns and tc in RETURN_TC):
                errs.append(_err(i, "transaction code", f"Transaction code '{tc}' is not valid.", "Use 22/27 (checking) or 32/37 (savings), or the prenote variants."))
            if not aba_valid(rdfi):
                errs.append(_err(i, "RDFI routing number", f"Routing number {rdfi} fails the check-digit test.", "Check the 9-digit ABA number with the payee's bank."))
            if not amt.isdigit():
                errs.append(_err(i, "amount", "Amount must be 10 digits in cents."))
            cents = int(amt) if amt.isdigit() else 0
            if tc in PRENOTE_CODES or tc in ("24", "29"):
                if cents != 0:
                    errs.append(_err(i, "amount", "Prenotes and zero-dollar entries must have a zero amount."))
            elif cents == 0 and not (allow_returns and tc in RETURN_TC):  # a returned prenote is a zero-dollar return
                errs.append(_err(i, "amount", "Amount must be greater than zero.", "Enter the amount in cents."))
            if not acct:
                errs.append(_err(i, "account number", "Account number is required."))
            if cur_batch["sec"] in ("WEB", "TEL") and tc in CREDIT_CODES:
                errs.append(_err(i, "transaction code", f"{cur_batch['sec']} entries must be debits.", "Use PPD for consumer credits."))
            if cur_batch["sec"] == "CTX" and False:
                pass
            e = ParsedEntry(i, batch_no, cur_batch["sec"], tc, rdfi, acct, cents, line[54:76].strip(), line[39:54].strip(), line[79:94], cur_batch["eff"], cur_batch["company_name"],
                            cur_batch["company_id"], cur_batch["desc"], [], errs)
            out.entries.append(e)
            last_entry = e
            cur_batch["entries"] += 1
            if rdfi[:8].isdigit():
                cur_batch["hash"] += int(rdfi[:8])
            if tc in CREDIT_CODES:
                cur_batch["cred"] += cents
                out.total_credit_cents += cents
            else:
                cur_batch["deb"] += cents
                out.total_debit_cents += cents
            if line[78] == "1" and last_entry:
                pass
        elif rt == "7":
            if last_entry is None:
                out.errors.append(_err(i, "addenda", "Addenda record without an entry."))
            else:
                last_entry.addenda.append(line[3:83].strip())
                if cur_batch:
                    cur_batch["entries"] += 1
        elif rt == "8":
            if cur_batch is None:
                out.errors.append(_err(i, "batch control", "Batch control without a batch header."))
                continue
            cnt, hsh, deb, cred = int(line[4:10] or 0), int(line[10:20] or 0), int(line[20:32] or 0), int(line[32:44] or 0)
            if cnt != cur_batch["entries"]:
                out.errors.append(_err(i, "batch entry/addenda count", f"Batch control says {cnt} entries but {cur_batch['entries']} were found.", "Recalculate the batch control record."))
            if hsh != cur_batch["hash"] % 10**10:
                out.errors.append(_err(i, "batch entry hash", "Entry hash in the batch control does not match the sum of RDFI routing numbers."))
            if deb != cur_batch["deb"] or cred != cur_batch["cred"]:
                out.errors.append(_err(i, "batch totals", "Debit/credit totals in the batch control do not match the entries.", "Recalculate the totals."))
            file_entries += cnt
            file_hash += cur_batch["hash"]
            file_deb += cur_batch["deb"]
            file_cred += cur_batch["cred"]
            cur_batch = None
        elif rt == "9":
            if line == "9" * W:
                continue
            seen_control = True
            c_batches, c_entries, c_hash, c_deb, c_cred = int(line[1:7] or 0), int(line[13:21] or 0), int(line[21:31] or 0), int(line[31:43] or 0), int(line[43:55] or 0)
            if c_batches != out.batches:
                out.errors.append(_err(i, "file control batch count", f"File control says {c_batches} batches but {out.batches} were found."))
            if c_entries != file_entries:
                out.errors.append(_err(i, "file control entry count", f"File control says {c_entries} entries/addenda but {file_entries} were found."))
            if c_hash != file_hash % 10**10:
                out.errors.append(_err(i, "file control entry hash", "File entry hash does not match."))
            if c_deb != file_deb or c_cred != file_cred:
                out.errors.append(_err(i, "file control totals", "File debit/credit totals do not match the batches."))
        else:
            out.errors.append(_err(i, "record type", f"Unknown record type '{rt}'."))
    if not seen_control:
        out.errors.append(_err(len(raw_lines), "file control", "The file has no File Control record (type 9)."))
    return out


def cents(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal(1)))
