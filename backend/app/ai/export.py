"""Brief export (RA-17): PDF and Excel. Numbers are the exact facts from the server; names are restored to real names because the file goes to the user who owns the data."""
from __future__ import annotations

import io
from typing import Any

from app.ai.runtime import RunState


def _txt(st: RunState, t: str | None) -> str:
    return st.facts.render(t or "", st.names).replace("−", "-")


def _latin(s: str) -> str:
    return s.encode("latin-1", "replace").decode("latin-1")


def _mc(pdf, h: float, text: str) -> None:  # noqa: ANN001
    """multi_cell that returns to the left margin, so the next block has room (fpdf2 leaves the cursor at the right edge by default)."""
    pdf.multi_cell(0, h, text, new_x="LMARGIN", new_y="NEXT")


def to_pdf(st: RunState, brief: dict, results: dict[str, dict]) -> bytes:
    from fpdf import FPDF
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 18)
    _mc(pdf, 9, _latin(brief["title"]))
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(90, 100, 90)
    _mc(pdf, 5, _latin(f"{brief.get('scope', '')} - as of {brief.get('as_of', '')}"))
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 13)
    _mc(pdf, 7, _latin(_txt(st, brief.get("headline"))))
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 10.5)
    for f in brief.get("key_findings", []):
        _mc(pdf, 5.5, _latin("- " + _txt(st, f["text"])))
    for sec in brief.get("sections", []):
        if sec.get("heading"):
            pdf.ln(3)
            pdf.set_font("Helvetica", "B", 12)
            _mc(pdf, 7, _latin(sec["heading"]))
            pdf.set_font("Helvetica", "", 10)
        for b in sec.get("blocks", []):
            if b.get("text"):
                _mc(pdf, 5.5, _latin(_txt(st, b["text"])))
            if b["type"] == "driver_bars":
                for r in (b.get("data") or {}).get("rows", []):
                    f = st.facts.get(r.get("fact") or "")
                    change = st.facts.render("{{" + f.id + "|delta}}", st.names) if f else r["change"]
                    _mc(pdf, 5.5, _latin(f"  {r['label']}: {change}"))
            res = results.get(b.get("result_id") or "")
            if b["type"] == "table" and res:
                cols = b.get("columns") or [c["name"] for c in res["columns"]][:5]
                w = 190 / max(len(cols), 1)
                pdf.set_font("Helvetica", "B", 8.5)
                for c in cols:
                    pdf.cell(w, 6, _latin(str(c).replace("_", " ").title())[:22], border="B")
                pdf.ln()
                pdf.set_font("Helvetica", "", 8.5)
                for r in res["rows"][:25]:
                    for c in cols:
                        pdf.cell(w, 5.5, _latin(str(r.get(c, "")))[:24])
                    pdf.ln()
                pdf.set_font("Helvetica", "", 10)
    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 8.5)
    pdf.set_text_color(90, 100, 90)
    for m in brief.get("method", []):
        _mc(pdf, 4.5, _latin("Source: " + m))
    for n in brief.get("freshness_notes", []):
        _mc(pdf, 4.5, _latin(n))
    return bytes(pdf.output())


def to_xlsx(st: RunState, brief: dict, results: dict[str, dict]) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Brief"
    ws.append([brief["title"]])
    ws.append([f"{brief.get('scope', '')} - as of {brief.get('as_of', '')}"])
    ws.append([])
    ws.append([_txt(st, brief.get("headline"))])
    for f in brief.get("key_findings", []):
        ws.append([_txt(st, f["text"])])
    ws.column_dimensions["A"].width = 120
    seen: set[str] = set()
    for sec in brief.get("sections", []):
        for b in sec.get("blocks", []):
            rid = b.get("result_id")
            res = results.get(rid or "")
            if not res or rid in seen:
                continue
            seen.add(rid)
            w = wb.create_sheet(f"Data {len(seen)}")
            cols = [c["name"] for c in res["columns"]]
            w.append([c.replace("_", " ").title() for c in cols])
            money = {c["name"] for c in res["columns"] if c.get("money")}
            for r in res["rows"]:
                row: list[Any] = []
                for c in cols:
                    v = r.get(c)
                    if c in money and v is not None:
                        try:
                            v = float(v)      # Excel needs a number; the exact decimal string stays in the facts
                        except (TypeError, ValueError):
                            pass
                    row.append(v)
                w.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
