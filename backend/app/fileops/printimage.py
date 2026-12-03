"""Print-image report parsing and splitting (FOPS-37, FOPS-38). Mainframe reports are text with an ASA carriage-control character in column 1:
' ' single space, '0' double space, '-' triple space, '+' overprint (print on the same line as before), '1' start a new page. A form feed also starts a page.
Keys (company, account, report date, product) are found on each page by regular expressions or fixed positions; pages are then grouped by those keys."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Page:
    no: int
    lines: list[str]
    keys: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(self.lines).rstrip() + "\n"


def parse_pages(raw: str, asa: bool = True) -> list[Page]:
    """Turn a print-image text into pages. Without ASA control characters (a plain text report), only form feeds break pages."""
    pages: list[list[str]] = []
    cur: list[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\f").split("\n"):
        ff = line.startswith("\f")
        line = line.lstrip("\f")
        ctl, body = (line[:1], line[1:]) if asa and line else (" ", line)
        if asa and ctl not in " 01-+" and line:  # not a control character: treat the whole line as text
            ctl, body = " ", line
        if ff or ctl == "1":
            if any(x.strip() for x in cur):
                pages.append(cur)
            cur = []
            if not body.strip() and not ff and ctl == "1" and not line[1:]:
                continue
        if ctl == "0":
            cur.append("")
        elif ctl == "-":
            cur += ["", ""]
        if ctl == "+" and cur:
            prev = cur[-1].ljust(len(body))
            cur[-1] = "".join(b if b != " " else p for p, b in zip(prev, body.ljust(len(prev)), strict=False)).rstrip()
            continue
        cur.append(body.rstrip())
    if any(x.strip() for x in cur):
        pages.append(cur)
    for p in pages:
        while p and not p[-1].strip():  # blank lines at the foot of a page carry no content
            p.pop()
    return [Page(i, p) for i, p in enumerate(pages, 1)]


def _fixed(rule: dict, page: Page) -> str | None:
    i = rule.get("line", 0)
    if i >= len(page.lines):
        return None
    v = page.lines[i][rule["start"]:rule["start"] + rule["length"]].strip()
    return v or None


def extract_keys(page: Page, rules: dict[str, list]) -> dict:
    """Run every rule against the top of the page (headers) first, then the whole page. First match for a key wins."""
    head = "\n".join(page.lines[:12])
    whole = page.text
    out: dict = {}
    for key, rs in rules.items():
        for r in rs:
            v = None
            if isinstance(r, dict):
                v = _fixed(r, page)
            else:
                m = re.search(r, head, re.IGNORECASE) or re.search(r, whole, re.IGNORECASE)
                v = m.group(1).strip() if m else None
            if v:
                out[key] = v
                break
    return out


def normalise_date(v: str | None) -> str | None:
    if not v:
        return None
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", v)
    if m:
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", v)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else None


def split(pages: list[Page], rules: dict[str, list], carry_forward: bool = False) -> tuple[dict[tuple, list[Page]], list[Page]]:
    """Group pages by (product, company, account, date). A page that has no company key but follows a page that has one (a continuation page with no header) stays with it when carry_forward is on.
    Pages with no usable company key at all are returned separately for the repair queue (FOPS-38)."""
    groups: dict[tuple, list[Page]] = {}
    unkeyed: list[Page] = []
    last: tuple | None = None
    for p in pages:
        p.keys = extract_keys(p, rules)
        k = p.keys
        if k.get("company"):
            gk = ((k.get("product") or "").upper().replace("-", "_"), k["company"].upper(), (k.get("account") or "")[-4:], normalise_date(k.get("report_date")) or "")
            last = gk
        elif carry_forward and last is not None:
            gk = last
        else:
            unkeyed.append(p)
            continue
        groups.setdefault(gk, []).append(p)
    return groups, unkeyed


def to_pdf(title: str, pages: list[str]) -> bytes:
    """A small valid PDF with the page layout kept: one monospaced page of text per report page, 66 lines per sheet (SRP-09). No PDF library needed."""
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1", "replace").decode("latin-1")
    sheets: list[list[str]] = []
    for pg in pages or [""]:
        ls = pg.rstrip("\n").split("\n")
        for i in range(0, max(len(ls), 1), 60):
            sheets.append(ls[i:i + 60])
    objs: list[str] = ["<< /Type /Catalog /Pages 2 0 R >>", ""]
    kids = []
    font_id = 3 + 2 * len(sheets)
    for n, ls in enumerate(sheets):
        body = "BT /F1 8 Tf 10 TL 36 756 Td " + " ".join(f"({esc(x[:110])}) Tj T*" for x in [f"{title}   page {n + 1} of {len(sheets)}", ""] + ls) + " ET"
        page_id, cont_id = 3 + 2 * n, 4 + 2 * n
        kids.append(f"{page_id} 0 R")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {cont_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>")
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(sheets)} >>"
    out, offs = "%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        offs.append(len(out.encode("latin-1", "replace")))
        out += f"{n} 0 obj\n{o}\nendobj\n"
    xref = len(out.encode("latin-1", "replace"))
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs) + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1", "replace")


def x12_table(raw: str) -> list[dict]:
    """A readable table for EDI 820 / 822: one row per segment with its name, a plain-language label and its elements (SRP-09)."""
    labels = {"ISA": "Interchange header", "GS": "Functional group header", "ST": "Transaction set header", "BPR": "Payment order / remittance", "TRN": "Trace number", "N1": "Party name", "RMR": "Remittance detail",
              "ENT": "Entity", "REF": "Reference", "DTM": "Date", "SE": "Transaction set trailer", "GE": "Functional group trailer", "IEA": "Interchange trailer", "ADX": "Adjustment", "NM1": "Name"}
    segs = [s.strip() for s in re.split(r"~\s*", raw) if s.strip()]
    rows = []
    for i, s in enumerate(segs, 1):
        el = s.split("*")
        rows.append({"no": i, "segment": el[0], "label": labels.get(el[0], "Segment"), "elements": el[1:]})
    return rows
