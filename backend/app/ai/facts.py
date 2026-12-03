"""Facts and grounding (FG-01..07). Every number a user sees on an AI surface is a Fact made by a query or an analysis tool; text refers to it with {{F12}} tokens.
The linter finds digits written outside tokens, the claim checker compares direction words with the facts they cite, and the pseudonymiser keeps real names out of prompts."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

TOKEN = re.compile(r"\{\{\s*(F\d+)(?:\|(\w+))?\s*\}\}")
NAME_TOKEN = re.compile(r"\b(ENTITY|CP|PAYEE|ACCT|USER|COMPANY)_\d{2,4}\b")
SYMBOL = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹", "CNY": "¥", "CHF": "CHF ", "SGD": "S$", "AUD": "A$", "CAD": "C$", "MXN": "MX$"}


@dataclass
class Fact:
    id: str
    value: Decimal | int | str
    unit: str = "number"            # currency | count | percent | days | number | text | date
    currency: str | None = None
    label: str = ""
    delta: Decimal | None = None    # signed change versus the comparison period, when there is one
    pct: Decimal | None = None      # delta as a percentage of the earlier value
    rank: int | None = None         # 1 = largest of rank_of
    rank_of: int | None = None
    source: dict = field(default_factory=dict)   # {result_id, sq_hash, tool, row_key, column, description, rows}
    as_of: str | None = None

    def sign(self) -> int:
        v = self.delta if self.delta is not None else (self.value if isinstance(self.value, (int, Decimal)) else 0)
        return (v > 0) - (v < 0)

    def public(self) -> dict:
        return {"id": self.id, "label": self.label, "text": format_fact(self), "delta_text": format_fact(self, "delta") if self.delta is not None else None, "pct_text": format_fact(self, "pct") if self.pct is not None else None,
                "unit": self.unit, "currency": self.currency, "sign": self.sign(), "source": self.source, "as_of": self.as_of}

    def for_model(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "label": self.label, "value": str(self.value), "unit": self.unit}
        if self.currency:
            d["currency"] = self.currency
        if self.delta is not None:
            d["delta"] = str(self.delta)
        if self.pct is not None:
            d["pct_change"] = str(self.pct)
        if self.rank:
            d["rank"] = f"{self.rank} of {self.rank_of}"
        return d


# ---- formatting ----------------------------------------------------------------------------------------------------------------------------
def _dec(v: Any) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return Decimal(0)


def compact_money(v: Decimal, sym: str, signed: bool = False) -> str:
    a = abs(v)
    sign = ("−" if v < 0 else ("+" if signed and v > 0 else ""))
    if a >= Decimal("1e9"):
        body = f"{(a / Decimal('1e9')).quantize(Decimal('0.1'))}B"
    elif a >= Decimal("1e6"):
        body = f"{(a / Decimal('1e6')).quantize(Decimal('0.1'))}M"
    elif a >= Decimal("1e4"):
        body = f"{(a / Decimal('1e3')).quantize(Decimal('0.1'))}K"
    else:
        body = f"{a.quantize(Decimal('1')):,}" if a >= 100 else f"{a.quantize(Decimal('0.01')):,}"
    return f"{sign}{sym}{body}"


def format_fact(f: Fact, mod: str | None = None) -> str:
    """Server-side display text. Money is compact above ten thousand; the exact value is always one click away in the provenance card."""
    if mod == "label":
        return f.label
    if mod == "delta" and f.delta is not None:
        return compact_money(f.delta, SYMBOL.get(f.currency or "USD", (f.currency or "") + " "), signed=True) if f.unit == "currency" else f"{'+' if f.delta > 0 else '−' if f.delta < 0 else ''}{abs(f.delta):,}"
    if mod == "pct" and f.pct is not None:
        return f"{'+' if f.pct > 0 else '−' if f.pct < 0 else ''}{abs(f.pct).quantize(Decimal('0.1'))}%"
    if mod == "signed" and isinstance(f.value, (int, Decimal)) and f.unit == "currency":
        return compact_money(_dec(f.value), SYMBOL.get(f.currency or "USD", (f.currency or "") + " "), signed=True)
    v = f.value
    if f.unit == "currency":
        return compact_money(_dec(v), SYMBOL.get(f.currency or "USD", (f.currency or "") + " "))
    if f.unit == "percent":
        return f"{_dec(v).quantize(Decimal('0.1'))}%"
    if f.unit == "count":
        return f"{int(_dec(v)):,}"
    if f.unit == "days":
        return f"{_dec(v).quantize(Decimal('0.1'))} days"
    return str(v) if not isinstance(v, Decimal) else f"{v:,}"


# ---- store -----------------------------------------------------------------------------------------------------------------------------------
class FactStore:
    """Facts for one session. IDs run F1, F2, ... across the session's runs so a follow-up can refer to an earlier one."""

    def __init__(self, start: int = 1):
        self.facts: dict[str, Fact] = {}
        self._n = start - 1
        self.new: list[str] = []

    def add(self, value: Any, unit: str = "number", label: str = "", currency: str | None = None, **kw: Any) -> Fact:
        self._n += 1
        f = Fact(id=f"F{self._n}", value=value, unit=unit, currency=currency, label=label, **kw)
        self.facts[f.id] = f
        self.new.append(f.id)
        return f

    def get(self, fid: str) -> Fact | None:
        return self.facts.get(fid)

    def drain_new(self) -> list[Fact]:
        out = [self.facts[i] for i in self.new]
        self.new = []
        return out

    @property
    def next_number(self) -> int:
        return self._n + 1

    # rendering ------------------------------------------------------------------------------------------------------------------------------
    def render(self, text: str, names: "Pseudonymiser | None" = None) -> str:
        """Plain text with tokens replaced, for exports and notifications."""
        def sub(m: re.Match) -> str:
            f = self.facts.get(m.group(1))
            return format_fact(f, m.group(2)) if f else "(unavailable)"
        out = TOKEN.sub(sub, text)
        return names.restore(out) if names else out

    def segments(self, text: str, names: "Pseudonymiser | None" = None) -> list[dict]:
        """Text split into pieces for the chat and Brief: plain text and fact chips. The browser draws a chip from the fact ID."""
        out: list[dict] = []
        pos = 0
        for m in TOKEN.finditer(text):
            if m.start() > pos:
                out.append({"t": "text", "v": names.restore(text[pos:m.start()]) if names else text[pos:m.start()]})
            f = self.facts.get(m.group(1))
            out.append({"t": "fact", "id": m.group(1), "mod": m.group(2), "text": format_fact(f, m.group(2)) if f else "?", "sign": f.sign() if f else 0})
            pos = m.end()
        if pos < len(text):
            out.append({"t": "text", "v": names.restore(text[pos:]) if names else text[pos:]})
        return out


# ---- number linter (FG-04) -------------------------------------------------------------------------------------------------------------------
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:st|nd|rd|th)?\b|\b20\d{2}\b|\bQ[1-4]\b|\b\d{1,2}(?::\d{2})?\s?(?:AM|PM|am|pm)\b|\b\d+\s?(?:-|to)\s?day\b|\b(?:last|past|next)\s+\d+\s+(?:days|weeks|months|quarters|years)\b|\b\d+\s+(?:days|weeks|months|years)\s+(?:ago)\b")
_ID = re.compile(r"\b[A-Z]{1,5}[-_]\d+\b|\b(?:R|BJ|FI|WF|AGT)-\d+\b|\b[A-Z]-[A-Z]{3}-\d{2}\b")
_LIST = re.compile(r"(?m)^\s*\d{1,2}[.)]\s")
_WORD_NUM = re.compile(r"\b(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)[- ]?)+(?:point\s+\w+\s+)?(?:hundred|thousand|million|billion|percent|per cent)\b|\b(?:\w+\s+)point\s+(?:one|two|three|four|five|six|seven|eight|nine|zero)\b", re.I)


def lint_numbers(text: str) -> list[str]:
    """Numbers written outside fact tokens. Dates, years, times, quarters, IDs and list numbering are allowed; everything else is returned for repair."""
    t = TOKEN.sub(" ", text)
    t = NAME_TOKEN.sub(" ", t)
    t = _LIST.sub(" ", t)
    t = _DATE.sub(" ", t)
    t = _ID.sub(" ", t)
    found = re.findall(r"[$€£¥₹]?\s?\d[\d,]*(?:\.\d+)?\s?(?:%|[KMBkmb]\b|percent|million|billion|thousand)?", t)
    found = [f.strip() for f in found if re.search(r"\d", f)]
    found += [m.group(0) for m in _WORD_NUM.finditer(t)]
    return found


# ---- claim checker (FG-05) -------------------------------------------------------------------------------------------------------------------
UP = re.compile(r"\b(increase[sd]?|higher|rose|rise[sn]?|grew|growth|up|gain(?:ed|s)?|jump(?:ed)?|climb(?:ed)?|surge[sd]?)\b", re.I)
DOWN = re.compile(r"\b(decrease[sd]?|lower|fell|fall(?:s|en)?|down|drop(?:ped|s)?|declin(?:e[sd]?|ing)|dip(?:ped|s)?|shrank|shortfall)\b", re.I)
TOP = re.compile(r"\b(largest|biggest|highest|greatest)\b", re.I)
BOTTOM = re.compile(r"\b(smallest|lowest)\b", re.I)


def check_claims(text: str, facts: FactStore) -> list[str]:
    """Sentences whose direction words disagree with the facts they cite, or that make a comparison with no fact behind it."""
    problems: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", TOKEN.sub(lambda m: m.group(0), text)):
        s = sent.strip()
        if not s:
            continue
        ids = [m.group(1) for m in TOKEN.finditer(s)]
        fs = [facts.get(i) for i in ids if facts.get(i)]
        words = TOKEN.sub(" ", s)
        up, down, top, bottom = UP.search(words), DOWN.search(words), TOP.search(words), BOTTOM.search(words)
        if not (up or down or top or bottom):
            continue
        if not fs:
            problems.append(f"'{s[:90]}' makes a comparison without a fact behind it.")
            continue
        signed = [f for f in fs if f.delta is not None or f.unit in ("currency", "number", "count", "percent")]
        if up and not down and not any(f.sign() > 0 for f in signed):
            if any(f.delta is not None for f in fs) or any(f.sign() < 0 for f in fs):
                problems.append(f"'{s[:90]}' says something went up, but the fact it cites went down or did not change.")
        if down and not up and not any(f.sign() < 0 for f in signed):
            if any(f.delta is not None for f in fs) or any(f.sign() > 0 for f in fs):
                problems.append(f"'{s[:90]}' says something went down, but the fact it cites went up or did not change.")
        ranked = [f for f in fs if f.rank]
        if top and ranked and not any(f.rank == 1 for f in ranked):
            problems.append(f"'{s[:90]}' calls something the largest, but the fact it cites is not ranked first.")
        if bottom and ranked and not any(f.rank == f.rank_of for f in ranked):
            problems.append(f"'{s[:90]}' calls something the smallest, but the fact it cites is not ranked last.")
    return problems


# ---- pseudonyms (GW-17, GW-18) ---------------------------------------------------------------------------------------------------------------
PII_COLUMNS = {"entity": "ENTITY", "recipient": "PAYEE", "originator": "CP", "merchant": "CP", "account_name": "ACCT", "account": "ACCT", "from_account": "ACCT", "to_account": "ACCT",
               "creator": "USER", "initiator": "USER", "decided_by": "USER", "actor": "USER", "user": "USER", "created_by": "USER", "bank": "CP", "loan": "ACCT"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
LONG_DIGITS = re.compile(r"(?<![\d.,])\d{9,17}(?![\d]|[.,]\d)")   # account-like runs; a money amount such as 459454443.83 is not one
TAX_ID = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{2}-\d{7}\b")


class Pseudonymiser:
    """Stable tokens for names within one session. `strict` replaces names before a prompt leaves the machine; the browser maps them back for display."""

    def __init__(self, strict: bool = True, mapping: dict[str, tuple[str, str]] | None = None):
        self.strict = strict
        self.by_real: dict[tuple[str, str], str] = {}
        self.by_token: dict[str, tuple[str, str]] = {}
        self._count: dict[str, int] = {}
        for tok, (kind, real) in (mapping or {}).items():
            self.by_token[tok] = (kind, real)
            self.by_real[(kind, real)] = tok
            self._count[kind] = max(self._count.get(kind, 0), int(tok.rsplit("_", 1)[1]))

    def token(self, kind: str, real: str) -> str:
        key = (kind, real)
        if key not in self.by_real:
            n = self._count.get(kind, 0) + 1
            self._count[kind] = n
            tok = f"{kind}_{n:03d}"
            self.by_real[key] = tok
            self.by_token[tok] = key
        return self.by_real[key]

    def restore(self, text: str) -> str:
        return NAME_TOKEN.sub(lambda m: self.by_token.get(m.group(0), ("", m.group(0)))[1], text)

    def mapping(self) -> dict[str, tuple[str, str]]:
        return dict(self.by_token)

    def table(self, columns: list[str], rows: list[dict]) -> list[dict]:
        """Rows for the model: names become tokens (strict), long digit runs are masked."""
        out = []
        for r in rows:
            n: dict[str, Any] = {}
            for k, v in r.items():
                if self.strict and k in PII_COLUMNS and isinstance(v, str) and v:
                    n[k] = self.token(PII_COLUMNS[k], v)
                elif isinstance(v, str):
                    n[k] = scrub(v)
                else:
                    n[k] = v
            out.append(n)
        return out


def scrub(text: str) -> str:
    """Never let an email, tax ID or long account-like number reach a prompt (GW-16, GW-20)."""
    text = EMAIL.sub("[email]", text)
    text = TAX_ID.sub("[id]", text)
    return LONG_DIGITS.sub("[number]", text)


def find_sensitive(text: str) -> list[str]:
    """For the redaction tests: patterns that must not appear in any request body."""
    return [*EMAIL.findall(text), *TAX_ID.findall(text), *LONG_DIGITS.findall(text)]
