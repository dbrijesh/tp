"""PDF generation (statements, advices, letters, reports, certificates). Decision: fpdf2 (pure Python) instead of WeasyPrint,
which needs native GTK libraries that are awkward on Windows. Behind one interface so WeasyPrint can replace it."""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime
from typing import Any

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.core.config import settings

BRAND = (84, 184, 72)
BRAND_DARK = (55, 138, 46)
TEXT = (28, 43, 26)
MUTED = (94, 107, 92)


def _latin(s: Any) -> str:
    """Core PDF fonts are Latin-1: replace anything outside it."""
    return str("" if s is None else s).encode("latin-1", "replace").decode("latin-1")


class Doc(FPDF):
    def __init__(self, title: str, bank_name: str = "Demo Bank", subtitle: str | None = None, landscape: bool = False):
        super().__init__(orientation="L" if landscape else "P", unit="mm", format="A4")
        self.doc_title, self.bank_name, self.subtitle = title, bank_name, subtitle
        self.set_auto_page_break(auto=True, margin=18)
        self.add_page()
        self.set_title(title)

    def header(self) -> None:
        self.set_fill_color(*BRAND)
        self.rect(0, 0, self.w, 4, "F")
        self.set_xy(10, 8)
        self.set_font("Helvetica", "B", 15)
        self.set_text_color(*BRAND_DARK)
        self.cell(0, 7, _latin(self.bank_name), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font("Helvetica", "B", 12)
        self.set_text_color(*TEXT)
        self.cell(0, 6, _latin(self.doc_title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if self.subtitle:
            self.set_font("Helvetica", "", 9)
            self.set_text_color(*MUTED)
            self.cell(0, 5, _latin(self.subtitle), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(2)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*MUTED)
        self.cell(0, 5, _latin(f"Generated {datetime.utcnow():%Y-%m-%d %H:%M} UTC  |  eTreasury {settings.release_version}  |  Page {self.page_no()}/{{nb}}"), align="C")

    def h2(self, text: str) -> None:
        self.ln(2)
        self.set_font("Helvetica", "B", 10.5)
        self.set_text_color(*BRAND_DARK)
        self.cell(0, 6, _latin(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(*BRAND)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(1.5)

    def para(self, text: str, size: float = 9.5) -> None:
        self.set_font("Helvetica", "", size)
        self.set_text_color(*TEXT)
        self.multi_cell(0, 5, _latin(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(1)

    def kv(self, rows: list[tuple[str, Any]], label_w: float = 55) -> None:
        for k, v in rows:
            self.set_font("Helvetica", "", 9)
            self.set_text_color(*MUTED)
            self.cell(label_w, 5.5, _latin(k))
            self.set_font("Helvetica", "B", 9)
            self.set_text_color(*TEXT)
            self.multi_cell(0, 5.5, _latin(v), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def table(self, headers: list[str], rows: list[list[Any]], widths: list[float] | None = None, aligns: list[str] | None = None, size: float = 8) -> None:
        usable = self.w - self.l_margin - self.r_margin
        widths = widths or [usable / len(headers)] * len(headers)
        k = usable / sum(widths)
        widths = [w * k for w in widths]
        aligns = aligns or ["L"] * len(headers)
        self.set_font("Helvetica", "B", size)
        self.set_fill_color(247, 249, 247)
        self.set_text_color(*TEXT)
        for h, w, a in zip(headers, widths, aligns, strict=False):
            self.cell(w, 6, _latin(h), border="B", align=a, fill=True)
        self.ln()
        self.set_font("Helvetica", "", size)
        for r in rows:
            if self.get_y() > self.h - 24:
                self.add_page()
                self.set_font("Helvetica", "B", size)
                for h, w, a in zip(headers, widths, aligns, strict=False):
                    self.cell(w, 6, _latin(h), border="B", align=a, fill=True)
                self.ln()
                self.set_font("Helvetica", "", size)
            for c, w, a in zip(r, widths, aligns, strict=False):
                txt = _latin(c)
                maxc = int(w / (size * 0.19))
                self.cell(w, 5, txt[:maxc] if len(txt) > maxc else txt, align=a)
            self.ln()

    def output_bytes(self) -> bytes:
        self.alias_nb_pages()
        return bytes(self.output())


def signature(payload: str) -> str:
    """Verification code printed on signed documents (account letters): HMAC of the content."""
    return hmac.new(settings.secret_key.encode(), payload.encode(), hashlib.sha256).hexdigest()[:20].upper()
