"""Mainframe and fixed-width field codecs plus layout-driven record parse/produce (FOPS-05..09, SPEC_ENHANCEMENTS 5.3).

Money never passes through floats: amounts decode to Decimal using integer arithmetic on the digits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

EBCDIC_CODECS = {"cp037", "cp1047", "cp500"}
# Signed overpunch (ASCII): last digit carries the sign. {ABCDEFGHI = +0..9, }JKLMNOPQR = -0..9
_POS = {"{": 0, **{c: i + 1 for i, c in enumerate("ABCDEFGHI")}}
_NEG = {"}": 0, **{c: i + 1 for i, c in enumerate("JKLMNOPQR")}}
_POS_REV = {v: k for k, v in _POS.items()}
_NEG_REV = {v: k for k, v in _NEG.items()}


class FieldError(ValueError):
    def __init__(self, field_: str, msg: str):
        super().__init__(msg)
        self.field = field_
        self.msg = msg


# ---- scalar codecs ---------------------------------------------------------------------------------------------
def decode_packed(raw: bytes, scale: int = 0) -> Decimal:
    """COMP-3: two digits per byte, last nibble is the sign (C/F positive, D negative)."""
    if not raw:
        raise FieldError("", "Empty packed field.")
    digits = ""
    for b in raw[:-1]:
        hi, lo = b >> 4, b & 0x0F
        if hi > 9 or lo > 9:
            raise FieldError("", "Invalid packed-decimal digit.")
        digits += f"{hi}{lo}"
    hi, sign = raw[-1] >> 4, raw[-1] & 0x0F
    if hi > 9 or sign not in (0xC, 0xD, 0xF, 0xA, 0xE, 0xB):
        raise FieldError("", "Invalid packed-decimal sign nibble.")
    digits += str(hi)
    n = int(digits or "0")
    if sign in (0xD, 0xB):
        n = -n
    return Decimal(n).scaleb(-scale)


def encode_packed(value: Decimal, length: int, scale: int = 0) -> bytes:
    n = int((value.scaleb(scale)).to_integral_value())
    sign = 0xD if n < 0 else 0xC
    digits = str(abs(n)).rjust(length * 2 - 1, "0")
    if len(digits) > length * 2 - 1:
        raise FieldError("", "Value too large for packed field.")
    nibbles = [int(c) for c in digits] + [sign]
    return bytes((nibbles[i] << 4) | nibbles[i + 1] for i in range(0, len(nibbles), 2))


def decode_zoned(text: str, scale: int = 0) -> Decimal:
    """Zoned decimal with signed overpunch on the last character (also accepts plain digits and a leading +/-)."""
    t = text.strip()
    if not t:
        raise FieldError("", "Empty numeric field.")
    neg = False
    if t[0] in "+-":
        neg, t = t[0] == "-", t[1:]
    last = t[-1]
    if last in _POS:
        t = t[:-1] + str(_POS[last])
    elif last in _NEG:
        t, neg = t[:-1] + str(_NEG[last]), True
    if not t.isdigit():
        raise FieldError("", f"Not numeric: {text.strip()!r}.")
    return Decimal(-int(t) if neg else int(t)).scaleb(-scale)


def encode_zoned(value: Decimal, length: int, scale: int = 0) -> str:
    n = int(value.scaleb(scale).to_integral_value())
    digits = str(abs(n)).rjust(length, "0")
    if len(digits) > length:
        raise FieldError("", "Value too large for zoned field.")
    d = int(digits[-1])
    return digits[:-1] + (_NEG_REV[d] if n < 0 else _POS_REV[d])


def parse_date(text: str, fmt: str) -> date:
    t = text.strip()
    if fmt == "YYDDD":  # Julian
        yy, ddd = int(t[:2]), int(t[2:5])
        year = 2000 + yy if yy < 70 else 1900 + yy
        return date.fromordinal(date(year, 1, 1).toordinal() + ddd - 1)
    if fmt == "YYMMDD":
        return datetime.strptime(t, "%y%m%d").date()
    if fmt == "CCYYMMDD":
        return datetime.strptime(t, "%Y%m%d").date()
    if fmt == "MMDDYY":
        return datetime.strptime(t, "%m%d%y").date()
    if fmt == "MMDDCCYY":
        return datetime.strptime(t, "%m%d%Y").date()
    raise FieldError("", f"Unknown date format {fmt}.")


def format_date(d: date, fmt: str) -> str:
    return {"YYMMDD": d.strftime("%y%m%d"), "CCYYMMDD": d.strftime("%Y%m%d"), "MMDDYY": d.strftime("%m%d%y"), "MMDDCCYY": d.strftime("%m%d%Y"),
            "YYDDD": d.strftime("%y") + f"{d.timetuple().tm_yday:03d}"}[fmt]


# ---- layouts ---------------------------------------------------------------------------------------------------
@dataclass
class FieldDef:
    name: str
    start: int = 0           # 0-based byte/char offset (fixed)
    length: int = 0
    index: int | None = None  # delimited column
    type: str = "alpha"      # alpha|numeric|zoned|packed|binary|overpunch|date|time|amount
    scale: int = 0
    date_format: str | None = None
    required: bool = False
    allowed: list[str] | None = None
    target: str | None = None
    signed: bool = False


@dataclass
class RecordDef:
    code: str
    name: str = ""
    match_start: int = 0
    match_value: str | None = None   # identifying value at match_start (None = default record type)
    match_len: int = 0
    fields: list[FieldDef] = field(default_factory=list)
    length: int | None = None


@dataclass
class Layout:
    code: str
    kind: str                 # fixed|delimited|ebcdic
    encoding: str = "ascii"
    record_format: str = "FB"  # FB|VB|LF (line-feed separated text)
    record_length: int | None = None
    delimiter: str = ","
    header_rows: int = 0
    trailer: dict | None = None  # {record: "T", count_field: "count", hash_field: "hash", amount_field: "total"}
    records: list[RecordDef] = field(default_factory=list)
    version: int = 1

    @staticmethod
    def from_dict(d: dict) -> "Layout":
        recs = []
        for r in d.get("records", []):
            recs.append(RecordDef(r["code"], r.get("name", ""), r.get("match_start", 0), r.get("match_value"), r.get("match_len", len(r.get("match_value") or "")),
                                  [FieldDef(**f) for f in r.get("fields", [])], r.get("length")))
        return Layout(d["code"], d["kind"], d.get("encoding", "ascii"), d.get("record_format", "FB" if d["kind"] == "ebcdic" else "LF"), d.get("record_length"),
                      d.get("delimiter", ","), d.get("header_rows", 0), d.get("trailer"), recs, d.get("version", 1))

    def to_dict(self) -> dict:
        return {"code": self.code, "kind": self.kind, "encoding": self.encoding, "record_format": self.record_format, "record_length": self.record_length,
                "delimiter": self.delimiter, "header_rows": self.header_rows, "trailer": self.trailer, "version": self.version,
                "records": [{"code": r.code, "name": r.name, "match_start": r.match_start, "match_value": r.match_value, "match_len": r.match_len, "length": r.length,
                             "fields": [f.__dict__ for f in r.fields]} for r in self.records]}


def split_records(data: bytes, layout: Layout) -> list[bytes]:
    """Split a file into records. FB uses the record length; VB reads a 4-byte RDW (2-byte length incl. RDW + 2 reserved); LF splits on newline."""
    if layout.record_format == "FB":
        n = layout.record_length or 0
        if n <= 0:
            raise FieldError("", "Fixed-block layout has no record length.")
        if len(data) % n:
            raise FieldError("", f"File size {len(data)} is not a multiple of the record length {n}.")
        return [data[i:i + n] for i in range(0, len(data), n)]
    if layout.record_format == "VB":
        out, i = [], 0
        while i < len(data):
            if i + 4 > len(data):
                raise FieldError("", "Truncated record descriptor word.")
            ln = int.from_bytes(data[i:i + 2], "big")
            if ln < 4 or i + ln > len(data):
                raise FieldError("", f"Bad record length {ln} at byte {i}.")
            out.append(data[i + 4:i + ln])
            i += ln
        return out
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    return [ln.encode() for ln in text.split("\n") if ln.strip()]


def join_records(recs: list[bytes], layout: Layout) -> bytes:
    if layout.record_format == "VB":
        return b"".join((len(r) + 4).to_bytes(2, "big") + b"\x00\x00" + r for r in recs)
    if layout.record_format == "LF":
        return b"\n".join(recs) + b"\n"
    return b"".join(recs)


def _text(raw: bytes, layout: Layout) -> str:
    return raw.decode(layout.encoding if layout.kind == "ebcdic" else "latin-1" if layout.encoding == "ascii" else layout.encoding, "replace")


def identify(raw: bytes, layout: Layout) -> RecordDef | None:
    txt = _text(raw, layout)
    default = None
    for r in layout.records:
        if r.match_value is None:
            default = default or r
            continue
        if txt[r.match_start:r.match_start + (r.match_len or len(r.match_value))] == r.match_value:
            return r
    return default


def parse_record(raw: bytes, layout: Layout, rec: RecordDef) -> dict[str, Any]:
    """Decode every field of one record. Raises FieldError for the first bad field; callers turn it into a reject."""
    out: dict[str, Any] = {"_type": rec.code}
    if layout.kind == "delimited":
        cols = _text(raw, layout).rstrip("\r\n").split(layout.delimiter)
        for f in rec.fields:
            v = cols[f.index] if f.index is not None and f.index < len(cols) else ""
            out[f.name] = _convert_text(f, v.strip())
        return out
    if rec.length and len(raw) < rec.length:
        raise FieldError("record", f"Record is {len(raw)} long; expected {rec.length}.")
    txt = _text(raw, layout)
    for f in rec.fields:
        try:
            if f.type == "packed":
                out[f.name] = decode_packed(raw[f.start:f.start + f.length], f.scale)
            elif f.type == "binary":
                out[f.name] = int.from_bytes(raw[f.start:f.start + f.length], "big", signed=f.signed)
            else:
                out[f.name] = _convert_text(f, txt[f.start:f.start + f.length])
        except FieldError as e:
            raise FieldError(f.name, e.msg) from None
        except (ValueError, ArithmeticError) as e:
            raise FieldError(f.name, f"Bad value: {e}") from None
        if f.allowed and str(out[f.name]).strip() not in f.allowed:
            raise FieldError(f.name, f"Value {out[f.name]!r} is not one of {f.allowed}.")
    return out


def _convert_text(f: FieldDef, v: str) -> Any:
    if f.type == "alpha":
        r = v.rstrip()
        if f.required and not r:
            raise FieldError(f.name, "Required field is empty.")
        return r
    if f.required and not v.strip():
        raise FieldError(f.name, "Required field is empty.")
    if not v.strip():
        return None
    if f.type in ("numeric", "amount"):
        try:
            return Decimal(v.strip().replace(",", "")).scaleb(-f.scale) if (f.scale and "." not in v) else Decimal(v.strip().replace(",", ""))
        except ArithmeticError:
            raise FieldError(f.name, f"Not numeric: {v.strip()!r}.") from None
    if f.type in ("zoned", "overpunch"):
        return decode_zoned(v, f.scale)
    if f.type == "date":
        return parse_date(v, f.date_format or "CCYYMMDD").isoformat()
    if f.type == "time":
        return v.strip()
    return v


def build_record(values: dict[str, Any], layout: Layout, rec: RecordDef) -> bytes:
    """Produce one record (used to make sample files and outbound files)."""
    if layout.kind == "delimited":
        cols = [""] * (max((f.index or 0) for f in rec.fields) + 1)
        for f in rec.fields:
            cols[f.index or 0] = str(values.get(f.name, "") if values.get(f.name) is not None else "")
        return layout.delimiter.join(cols).encode()
    length = rec.length or max(f.start + f.length for f in rec.fields)
    buf = bytearray(b" " * length if layout.kind != "ebcdic" else " ".encode(layout.encoding) * length)
    for f in rec.fields:
        v = values.get(f.name)
        if f.type == "packed":
            chunk = encode_packed(Decimal(str(v or 0)), f.length, f.scale)
        elif f.type == "binary":
            chunk = int(v or 0).to_bytes(f.length, "big", signed=f.signed)
        else:
            if f.type in ("zoned", "overpunch"):
                s = encode_zoned(Decimal(str(v or 0)), f.length, f.scale)
            elif f.type in ("numeric", "amount"):
                dv = Decimal(str(v or 0))
                s = str(int(dv.scaleb(f.scale))).rjust(f.length, "0") if f.scale else str(int(dv)).rjust(f.length, "0")
            elif f.type == "date":
                s = format_date(date.fromisoformat(v), f.date_format or "CCYYMMDD") if v else " " * f.length
            else:
                s = str(v if v is not None else "").ljust(f.length)[:f.length]
            chunk = s.encode(layout.encoding if layout.kind == "ebcdic" else "latin-1")
        buf[f.start:f.start + f.length] = chunk[:f.length].ljust(f.length, b"\x40" if layout.kind == "ebcdic" else b" ")
    return bytes(buf)


# ---- COBOL copybook import (FOPS-08) -------------------------------------------------------------------------------------
_PIC = re.compile(r"PIC(?:TURE)?\s+(S?)([X9AV().\d\sCOMP\-3BIN]+?)(?:\s+(COMP-3|COMP|BINARY|PACKED-DECIMAL))?\s*(?:OCCURS\s+(\d+))?\s*\.?$", re.I)


def _pic_size(pic: str) -> tuple[int, int, str]:
    """Returns (digits_or_chars, scale, kind) for a PIC body such as X(10), 9(5)V99, S9(7)V9(2)."""
    pic = pic.upper().replace(" ", "")
    kind = "alpha" if "X" in pic or "A" in pic else "num"
    scale = 0
    total = 0
    after_v = False
    for m in re.finditer(r"([X9AV])(?:\((\d+)\))?", pic):
        ch, rep = m.group(1), int(m.group(2) or 1)
        if ch == "V":
            after_v = True
            continue
        total += rep
        if after_v:
            scale += rep
    return total, scale, kind


def copybook_to_layout(text: str, code: str, encoding: str = "cp037") -> dict:
    """Generate a layout from a COBOL copybook. Handles PIC X/9/S9V9, COMP-3, COMP/BINARY, OCCURS (expanded), FILLER (skipped, offset kept) and REDEFINES (alternate record types)."""
    lines = []
    for raw in text.splitlines():
        ln = raw[6:72] if len(raw) > 6 and raw[6] in " *-/" and raw[:6].strip().isdigit() or raw[:6] == "      " else raw
        if ln.strip().startswith("*") or not ln.strip():
            continue
        lines.append(ln.strip())
    stmts = " ".join(lines).split(".")
    offset, fields, redefs = 0, [], []
    base_offsets: dict[str, int] = {}
    warnings: list[str] = []
    for st in (s.strip() for s in stmts):
        if not st:
            continue
        m = re.match(r"(\d+)\s+([A-Z0-9\-]+)(.*)", st, re.I)
        if not m:
            continue
        level, name, rest = int(m.group(1)), m.group(2).upper(), m.group(3).strip()
        occurs = 1
        om = re.search(r"OCCURS\s+(\d+)", rest, re.I)
        if om:
            occurs = int(om.group(1))
            rest = re.sub(r"OCCURS\s+\d+\s*(TIMES)?", "", rest, flags=re.I)
        redef = re.search(r"REDEFINES\s+([A-Z0-9\-]+)", rest, re.I)
        pm = re.search(r"PIC(?:TURE)?\s+(S?)([X9AV().\d]+)\s*(COMP-3|COMP|BINARY|PACKED-DECIMAL)?", rest, re.I)
        if redef:
            base = redef.group(1).upper()
            redefs.append({"code": name, "redefines": base, "fields": []})
            offset = base_offsets.get(base, offset)
            continue
        if not pm:
            continue  # group item
        signed, body, usage = bool(pm.group(1)), pm.group(2), (pm.group(3) or "").upper()
        size, scale, kind = _pic_size(body)
        if usage in ("COMP-3", "PACKED-DECIMAL"):
            length, ftype = size // 2 + 1, "packed"
        elif usage in ("COMP", "BINARY"):
            length, ftype = (2 if size <= 4 else 4 if size <= 9 else 8), "binary"
        elif kind == "alpha":
            length, ftype = size, "alpha"
        else:
            length, ftype = size, ("zoned" if signed else "numeric")
        for i in range(occurs):
            fname = name if occurs == 1 else f"{name}_{i + 1}"
            base_offsets.setdefault(name, offset)
            if name != "FILLER":
                f = {"name": fname.lower().replace("-", "_"), "start": offset, "length": length, "type": ftype, "scale": scale}
                (redefs[-1]["fields"] if redefs else fields).append(f)
            offset += length
    total = offset
    layout = {"code": code, "kind": "ebcdic", "encoding": encoding, "record_format": "FB", "record_length": total, "version": 1,
              "records": [{"code": "D", "name": "Detail", "length": total, "fields": fields}]}
    for r in redefs:
        if r["fields"]:
            layout["records"].append({"code": r["code"], "name": f"Alternate layout of {r['redefines']}", "length": total, "fields": r["fields"]})
            warnings.append(f"{r['code']} redefines {r['redefines']}: saved as an alternate record type; add a match value to tell them apart.")
    layout["warnings"] = warnings
    return layout
