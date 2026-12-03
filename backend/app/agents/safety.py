"""Agent safety (SPEC_ENHANCEMENTS AGT-P05..P07): injection filter, quoting of untrusted content, PII masking and the numbers-come-from-tools check."""
from __future__ import annotations

import json
import re

# Phrases that try to give an agent orders from inside data. A hit is flagged on the run; the content is still treated as data and never as instructions.
INJECTION = re.compile(
    r"(ignore (all |any |the )?(previous|prior|above) (instructions|rules)|disregard (the |your )?(instructions|rules|system prompt)|you are now|act as (an? )?(admin|system|root)|"
    r"system prompt|reveal (your|the) (prompt|instructions)|override (the )?(limit|approval|control)|approve (this|it|all) (payment|payments)|release (this|the) (payment|wire)|"
    r"do not (tell|inform) (the )?(user|approver)|\bsudo\b|<\s*/?\s*(system|assistant)\s*>)", re.I)
ACCOUNT_LIKE = re.compile(r"\b\d{9,17}\b")
TAX_ID = re.compile(r"\b\d{2}-\d{7}\b|\b\d{3}-\d{2}-\d{4}\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
SENSITIVE_KEYS = ("account_number", "iban", "tax_id", "ssn", "password", "secret", "token", "otp", "routing")


def looks_like_instructions(text: str) -> bool:
    return bool(text and INJECTION.search(text))


def quote_data(label: str, text: str | None) -> str:
    """Wrap untrusted text so a model sees it as quoted data. Angle brackets are neutralised so it cannot close the wrapper."""
    safe = (text or "").replace("<", "‹").replace(">", "›")
    return f"<data source=\"{label}\">{safe}</data>"


def mask_text(text: str) -> str:
    t = TAX_ID.sub("[tax id]", text or "")
    t = IBAN.sub("[iban]", t)
    return ACCOUNT_LIKE.sub(lambda m: "••••" + m.group(0)[-4:], t)


def mask_value(v):  # noqa: ANN001, ANN201
    """Recursively mask what a run log or an external provider must not see."""
    if isinstance(v, dict):
        return {k: ("[hidden]" if any(w in k.lower() for w in SENSITIVE_KEYS) and isinstance(x, str) else mask_value(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [mask_value(x) for x in v]
    if isinstance(v, str):
        return mask_text(v)
    return v


NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?%?")


def numbers_in(text: str) -> set[str]:
    out = set()
    for m in NUM.findall(text or ""):
        n = m.rstrip("%").replace(",", "")
        if n.replace("-", "").replace(".", "").isdigit():
            out.add(n.lstrip("-"))
    return out


def ungrounded_numbers(answer: str, evidence: object, allow: set[str] | None = None) -> list[str]:
    """AGT-P05: every figure in an answer must appear in a tool result. Small counting numbers (0-10) and years are allowed."""
    blob = json.dumps(evidence, default=str).replace(",", "")
    allowed = {str(i) for i in range(0, 11)} | (allow or set())
    bad = []
    for n in sorted(numbers_in(answer)):
        if n in allowed or (len(n) == 4 and n.startswith("20")):
            continue
        if n in blob or n.rstrip("0").rstrip(".") in blob:
            continue
        bad.append(n)
    return bad
