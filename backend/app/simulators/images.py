"""Synthetic check images with Pillow (SPEC 10): front with MICR line, back with endorsement. Deterministic from the item data."""
from __future__ import annotations

import hashlib
import io
import random
from decimal import Decimal
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

W, H = 760, 340
ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
        "Seventeen", "Eighteen", "Nineteen"]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _words(n: int) -> str:
    if n == 0:
        return "Zero"
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (" " + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + " Hundred" + (" " + _words(n % 100) if n % 100 else "")
    if n < 1_000_000:
        return _words(n // 1000) + " Thousand" + (" " + _words(n % 1000) if n % 1000 else "")
    return _words(n // 1_000_000) + " Million" + (" " + _words(n % 1_000_000) if n % 1_000_000 else "")


def amount_words(amount: Decimal) -> str:
    whole = int(amount)
    cents = int((amount - whole) * 100)
    return f"{_words(whole)} and {cents:02d}/100"


def _font(size: int, bold: bool = False):  # noqa: ANN202
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # old Pillow
        return ImageFont.load_default()


@lru_cache(maxsize=512)
def check_png(side: str, number: str, amount: str, payee: str, payer: str, date: str, routing: str, account: str, memo: str, kind: str = "check") -> bytes:
    seed = int(hashlib.sha256(f"{number}{amount}{payee}".encode()).hexdigest()[:8], 16)
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H), (252, 250, 240) if kind == "check" else (245, 248, 245))
    d = ImageDraw.Draw(img)
    # light security pattern
    for y in range(0, H, 6):
        d.line([(0, y), (W, y)], fill=(244, 242, 232) if kind == "check" else (238, 243, 238), width=1)
    d.rectangle([4, 4, W - 5, H - 5], outline=(120, 150, 118), width=2)
    if side == "front":
        d.text((30, 22), payer[:44], fill=(30, 40, 30), font=_font(20))
        d.text((30, 48), "Payer account holder", fill=(110, 120, 110), font=_font(12))
        d.text((W - 190, 24), f"No. {number}", fill=(30, 40, 30), font=_font(20))
        d.text((W - 190, 60), f"Date  {date}", fill=(30, 40, 30), font=_font(16))
        d.text((30, 105), "PAY TO THE", fill=(90, 100, 90), font=_font(11))
        d.text((30, 118), "ORDER OF", fill=(90, 100, 90), font=_font(11))
        d.text((110, 110), (payee or "—")[:46], fill=(15, 25, 80), font=_font(22))
        d.line([(105, 138), (W - 200, 138)], fill=(80, 90, 80), width=1)
        d.rectangle([W - 190, 100, W - 30, 140], outline=(60, 70, 60), width=2)
        d.text((W - 180, 108), f"$ {Decimal(amount):,.2f}", fill=(15, 25, 80), font=_font(22))
        d.text((30, 165), amount_words(Decimal(amount))[:70] + "  DOLLARS", fill=(15, 25, 80), font=_font(18))
        d.line([(30, 190), (W - 30, 190)], fill=(80, 90, 80), width=1)
        d.text((30, 215), "Demo Bank", fill=(55, 138, 46), font=_font(18))
        d.text((30, 238), f"MEMO {memo[:28]}", fill=(60, 70, 60), font=_font(14))
        # signature squiggle
        pts, x, y = [], W - 280, 235
        for _ in range(26):
            x += rnd.randint(4, 9)
            y = 235 + rnd.randint(-14, 14)
            pts.append((x, y))
        d.line(pts, fill=(20, 30, 90), width=2)
        d.line([(W - 290, 252), (W - 30, 252)], fill=(80, 90, 80), width=1)
        micr = f"C{number.zfill(6)}C A{routing}A {account}C"
        d.text((40, H - 50), micr, fill=(10, 10, 10), font=_font(24))
    else:
        d.text((30, 22), "ENDORSE HERE", fill=(110, 120, 110), font=_font(13))
        d.line([(30, 60), (W // 2, 60)], fill=(80, 90, 80), width=1)
        d.line([(30, 100), (W // 2, 100)], fill=(80, 90, 80), width=1)
        d.text((40, 70), "FOR DEPOSIT ONLY", fill=(15, 25, 80), font=_font(18))
        d.text((40, 108), (payee or "")[:34], fill=(15, 25, 80), font=_font(16))
        d.text((W // 2 + 30, 160), f"Bank of first deposit  {rnd.randint(10**8, 10**9 - 1)}", fill=(130, 60, 60), font=_font(13))
        d.text((W // 2 + 30, 185), f"Processed {date}", fill=(130, 60, 60), font=_font(13))
        d.ellipse([W - 190, 220, W - 40, 310], outline=(130, 60, 60), width=2)
        d.text((W - 168, 255), "CLEARED", fill=(130, 60, 60), font=_font(18))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
