"""SWIFT MT text builders and parsers: MT103 (customer transfer), MT940/MT942 (statements), MT192 (cancellation request) - PAY-15, RPT-06."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from app.formats import validators

SWIFT_X = re.compile(r"^[A-Za-z0-9/\-?:().,'+ \r\n&*%#$@!=]*$")


def _amt(v: Decimal) -> str:
    """MT amounts use a comma as decimal separator and always contain one."""
    s = format(v.quantize(Decimal("0.01")) if v == v.quantize(Decimal("0.01")) else v, "f")
    return s.replace(".", ",")


def _parse_amt(s: str) -> Decimal:
    return Decimal(s.replace(",", "."))


def _lines(text: str, width: int = 35, count: int = 4) -> list[str]:
    out, cur = [], ""
    for w in text.replace("\n", " ").split():
        if len(cur) + len(w) + (1 if cur else 0) > width:
            out.append(cur)
            cur = w[:width]
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out[:count]


@dataclass
class Mt103:
    reference: str
    value_date: date
    currency: str
    amount: Decimal
    ordering_account: str
    ordering_name: str
    ordering_address: list[str]
    beneficiary_account: str
    beneficiary_name: str
    beneficiary_address: list[str]
    charges: str = "SHA"
    sender_bic: str = "DEMOUS33XXX"
    receiver_bic: str = "DEUTDEFFXXX"
    beneficiary_bank_bic: str | None = None
    intermediary_bic: str | None = None
    remittance: str = ""
    uetr: str | None = None
    instructed_currency: str | None = None
    instructed_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    regulatory: str | None = None
    purpose: str | None = None


def build_mt103(m: Mt103) -> str:
    b = ["{1:F01" + m.sender_bic[:8].ljust(8, "X") + "AXXX0000000000}", "{2:I103" + m.receiver_bic[:8].ljust(8, "X") + "XXXXN}"]
    if m.uetr:
        b.append("{3:{121:" + m.uetr + "}}")
    body = [f":20:{m.reference[:16]}", ":23B:CRED"]
    body.append(f":32A:{m.value_date:%y%m%d}{m.currency}{_amt(m.amount)}")
    if m.instructed_currency and m.instructed_amount:
        body.append(f":33B:{m.instructed_currency}{_amt(m.instructed_amount)}")
    body.append(f":50K:/{m.ordering_account[:34]}")
    body += [m.ordering_name[:35]] + [a[:35] for a in m.ordering_address[:3]]
    if m.intermediary_bic:
        body.append(f":56A:{m.intermediary_bic}")
    if m.beneficiary_bank_bic:
        body.append(f":57A:{m.beneficiary_bank_bic}")
    body.append(f":59:/{m.beneficiary_account[:34]}")
    body += [m.beneficiary_name[:35]] + [a[:35] for a in m.beneficiary_address[:3]]
    if m.remittance:
        body.append(":70:" + "\n".join(_lines(m.remittance)))
    body.append(f":71A:{m.charges}")
    if m.exchange_rate:
        body.append(f":36:{_amt(m.exchange_rate)}")
    ins = []
    if m.regulatory:
        ins.append(f"/REGREP/{m.regulatory[:30]}")
    if m.purpose:
        ins.append(f"/PURP/{m.purpose[:30]}")
    if ins:
        body.append(":72:" + "\n".join(ins))
    return "".join(b) if False else "".join(b) + "{4:\n" + "\n".join(body) + "\n-}"


def parse_fields(text: str) -> dict[str, list[str]]:
    """Return {tag: [value, ...]} for the text block of an MT message."""
    m = re.search(r"\{4:\s*(.*?)\s*-\}", text, re.S)
    block = m.group(1) if m else text
    fields: dict[str, list[str]] = {}
    for part in re.split(r"\n(?=:\d{2}[A-Z]?:)", "\n" + block.strip()):
        part = part.strip("\n")
        mm = re.match(r":(\d{2}[A-Z]?):(.*)", part, re.S)
        if mm:
            fields.setdefault(mm.group(1), []).append(mm.group(2))
    return fields


def parse_mt103(text: str) -> dict:
    f = parse_fields(text)
    out = {"reference": (f.get(":20") or f.get("20") or [""])[0]}
    v32 = f.get("32A", [""])[0]
    mm = re.match(r"(\d{6})([A-Z]{3})([\d,]+)", v32)
    if mm:
        out.update(value_date=datetime.strptime(mm.group(1), "%y%m%d").date(), currency=mm.group(2), amount=_parse_amt(mm.group(3)))
    out["charges"] = f.get("71A", [""])[0].strip()
    out["ordering"] = f.get("50K", f.get("50A", [""]))[0]
    out["beneficiary"] = f.get("59", f.get("59A", [""]))[0]
    out["remittance"] = " ".join(f.get("70", [""])[0].split("\n"))
    out["uetr"] = (re.search(r"\{121:([0-9a-f\-]{36})\}", text) or [None, None])[1]
    return out


def validate_mt103(text: str) -> list[dict]:
    """Field-level validation with plain-English hints (PAY-09)."""
    issues: list[dict] = []

    def bad(field_: str, msg: str) -> None:
        issues.append({"field": field_, "message": msg, "code": "FORMAT", "path": field_, "line": None, "value": None})

    m4 = re.search(r"\{4:\s*(.*?)\s*-\}", text, re.S)
    if not SWIFT_X.match(m4.group(1) if m4 else text):  # only the text block (block 4) is held to the X character set
        bad("character set", "The message has characters outside the SWIFT X character set (for example accented letters or underscores). Replace them with plain letters.")
    f = parse_fields(text)
    ref = (f.get("20") or [""])[0].strip()
    if not ref:
        bad(":20: Sender's reference", "The sender's reference is missing.")
    elif len(ref) > 16:
        bad(":20: Sender's reference", f"The reference is {len(ref)} characters; the maximum is 16.")
    elif ref.startswith("/") or ref.endswith("/") or "//" in ref:
        bad(":20: Sender's reference", "The reference must not start or end with a slash or contain two slashes in a row.")
    v32 = (f.get("32A") or [""])[0]
    mm = re.fullmatch(r"(\d{6})([A-Z]{3})(\d{1,12},\d{0,2})", v32 or "")
    if not mm:
        bad(":32A: Value date, currency, amount", "Use YYMMDD, a 3-letter currency, then the amount with a comma as decimal separator (for example 261002USD1250,00).")
    if (f.get("71A") or [""])[0].strip() not in ("OUR", "SHA", "BEN"):
        bad(":71A: Details of charges", "Charges must be OUR, SHA or BEN.")
    b59 = (f.get("59") or [""])[0].split("\n")
    if len(b59) < 2 or not b59[0].startswith("/"):
        bad(":59: Beneficiary", "Beneficiary needs an account line starting with '/' followed by the beneficiary's name.")
    for t in ("50K", "59"):
        for line in (f.get(t) or [""])[0].split("\n"):
            if len(line) > 35 and not line.startswith("/"):
                bad(f":{t}:", f"A line is {len(line)} characters; each line can hold at most 35.")
    for tag in ("56A", "57A"):
        if tag in f and not validators.bic_valid(f[tag][0].strip()):
            bad(f":{tag}: Account with institution", validators.bic_hint(f[tag][0].strip()) or "BIC format is not valid.")
    r70 = (f.get("70") or [""])[0].split("\n")
    if len(r70) > 4 or any(len(x) > 35 for x in r70):
        bad(":70: Remittance information", "Remittance can hold 4 lines of 35 characters. Shorten the text.")
    return issues


# ---- MT940 / MT942 ---------------------------------------------------------------------------------------------------
@dataclass
class MtLine:
    value_date: date
    entry_date: date
    credit: bool
    amount: Decimal
    type_code: str = "NTRF"
    reference: str = "NONREF"
    bank_reference: str = ""
    details: str = ""


@dataclass
class MtStatement:
    reference: str
    account: str
    currency: str
    statement_no: str
    opening: Decimal
    closing: Decimal
    opening_date: date
    closing_date: date
    lines: list[MtLine] = field(default_factory=list)
    available_closing: Decimal | None = None


def _bal(v: Decimal, d: date, ccy: str) -> str:
    return f"{'C' if v >= 0 else 'D'}{d:%y%m%d}{ccy}{_amt(abs(v))}"


def build_mt940(s: MtStatement) -> str:
    out = [f":20:{s.reference[:16]}", f":25:{s.account[:35]}", f":28C:{s.statement_no}", f":60F:{_bal(s.opening, s.opening_date, s.currency)}"]
    for ln in s.lines:
        out.append(f":61:{ln.value_date:%y%m%d}{ln.entry_date:%m%d}{'C' if ln.credit else 'D'}{_amt(ln.amount)}N{ln.type_code}{ln.reference[:16]}//{ln.bank_reference[:16]}")
        if ln.details:
            out.append(":86:" + "\n".join(_lines(ln.details, 65, 6)))
    out.append(f":62F:{_bal(s.closing, s.closing_date, s.currency)}")
    if s.available_closing is not None:
        out.append(f":64:{_bal(s.available_closing, s.closing_date, s.currency)}")
    return "\n".join(out) + "\n-"


def build_mt942(reference: str, account: str, currency: str, statement_no: str, as_of: datetime, lines: list[MtLine], floor_limit: Decimal = Decimal(0)) -> str:
    out = [f":20:{reference[:16]}", f":25:{account[:35]}", f":28C:{statement_no}", f":34F:{currency}{_amt(floor_limit)}", f":13D:{as_of:%y%m%d%H%M}+0000"]
    for ln in lines:
        out.append(f":61:{ln.value_date:%y%m%d}{ln.entry_date:%m%d}{'C' if ln.credit else 'D'}{_amt(ln.amount)}N{ln.type_code}{ln.reference[:16]}//{ln.bank_reference[:16]}")
        if ln.details:
            out.append(":86:" + "\n".join(_lines(ln.details, 65, 6)))
    d = [x for x in lines if not x.credit]
    c = [x for x in lines if x.credit]
    out.append(f":90D:{len(d)}{currency}{_amt(sum((x.amount for x in d), Decimal(0)))}")
    out.append(f":90C:{len(c)}{currency}{_amt(sum((x.amount for x in c), Decimal(0)))}")
    return "\n".join(out) + "\n-"


def parse_mt940(text: str) -> list[MtStatement]:
    """Parse MT940 or MT942 (several messages separated by '-')."""
    out: list[MtStatement] = []
    for chunk in re.split(r"\n-\s*(?:\n|$)", text.strip() + "\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        f = parse_fields(chunk)
        if not f.get("25"):
            continue
        cur = "USD"
        opening = closing = Decimal(0)
        od = cd = date.today()
        for key in ("60F", "60M", "34F"):
            if key in f:
                m = re.match(r"([CD])?(\d{6})?([A-Z]{3})([\d,]+)", f[key][0])
                if m:
                    cur = m.group(3)
                    if key.startswith("60") and m.group(1):
                        opening = _parse_amt(m.group(4)) * (1 if m.group(1) == "C" else -1)
                        od = datetime.strptime(m.group(2), "%y%m%d").date()
        if "62F" in f or "62M" in f:
            m = re.match(r"([CD])(\d{6})([A-Z]{3})([\d,]+)", (f.get("62F") or f.get("62M"))[0])
            closing = _parse_amt(m.group(4)) * (1 if m.group(1) == "C" else -1)
            cd = datetime.strptime(m.group(2), "%y%m%d").date()
        avail = None
        if "64" in f:
            m = re.match(r"([CD])(\d{6})([A-Z]{3})([\d,]+)", f["64"][0])
            avail = _parse_amt(m.group(4)) * (1 if m.group(1) == "C" else -1)
        lines: list[MtLine] = []
        # :61: and :86: alternate, so walk the raw text
        for m61 in re.finditer(r":61:(\d{6})(\d{4})?([CD])R?([\d,]+)N(\w{3})([^\n/]*)(?://([^\n]*))?(?:\n:86:(.*?))?(?=\n:\d{2}[A-Z]?:|\Z)", chunk, re.S):
            vd = datetime.strptime(m61.group(1), "%y%m%d").date()
            ed = date(vd.year, int(m61.group(2)[:2]), int(m61.group(2)[2:])) if m61.group(2) else vd
            lines.append(MtLine(vd, ed, m61.group(3) == "C", _parse_amt(m61.group(4)), m61.group(5), m61.group(6).strip(), (m61.group(7) or "").strip(),
                                " ".join((m61.group(8) or "").split("\n"))))
        out.append(MtStatement(reference=f.get("20", [""])[0].strip(), account=f["25"][0].strip(), currency=cur, statement_no=f.get("28C", [""])[0].strip(), opening=opening,
                               closing=closing, opening_date=od, closing_date=cd, lines=lines, available_closing=avail))
    return out


def build_mt192(reference: str, related_reference: str, original_mt: str, original_date: date, reason: str, sender_bic: str = "DEMOUS33XXX", receiver_bic: str = "DEUTDEFFXXX") -> str:
    """Request for cancellation (wire recall). Reason codes: DUPL, FRAD, TECH, CUST."""
    return ("{1:F01" + sender_bic[:8].ljust(8, "X") + "AXXX0000000000}{2:I192" + receiver_bic[:8].ljust(8, "X") + "XXXXN}{4:\n" + f":20:{reference[:16]}\n:21:{related_reference[:16]}\n"
            f":11S:{original_mt}\n{original_date:%y%m%d}\n:79:/{reason}/REQUEST FOR CANCELLATION\nPLEASE RETURN FUNDS IF NOT YET CREDITED\n-}}")
