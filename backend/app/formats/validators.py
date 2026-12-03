"""Identifier validators: ABA check digit, IBAN mod-97, BIC format, local clearing codes."""
from __future__ import annotations

import re

IBAN_LENGTHS = {"AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27,
                "GB": 22, "GR": 27, "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27, "MT": 31,
                "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24, "AE": 23, "SA": 24, "TR": 26, "IL": 23}
IBAN_COUNTRIES = set(IBAN_LENGTHS)
BIC_RE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


def aba_valid(aba: str) -> bool:
    if not re.fullmatch(r"\d{9}", aba or ""):
        return False
    d = [int(c) for c in aba]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def aba_complete(first8: str) -> str:
    """Compute the ABA check digit for 8 leading digits (used by the seed to make valid fictional routing numbers)."""
    d = [int(c) for c in first8]
    chk = (10 - (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5])) % 10) % 10
    return first8 + str(chk)


def iban_valid(iban: str) -> bool:
    iban = re.sub(r"\s", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban):
        return False
    if iban[:2] in IBAN_LENGTHS and len(iban) != IBAN_LENGTHS[iban[:2]]:
        return False
    rearr = iban[4:] + iban[:4]
    num = "".join(str(int(c, 36)) for c in rearr)
    return int(num) % 97 == 1


def iban_make(country: str, bban: str) -> str:
    rearr = bban + country + "00"
    num = "".join(str(int(c, 36)) for c in rearr)
    chk = 98 - int(num) % 97
    return f"{country}{chk:02d}{bban}"


def bic_valid(bic: str) -> bool:
    return bool(BIC_RE.fullmatch((bic or "").upper()))


def bic_hint(bic: str) -> str | None:
    """Plain-English fix hint (PAY-09)."""
    b = (bic or "").upper()
    if len(b) not in (8, 11):
        return f"Creditor agent BIC must be 8 or 11 characters; you entered {len(b)}."
    if not bic_valid(b):
        return "Creditor agent BIC must be 4 letters (bank), 2 letters (country), 2 letters or digits (location) and an optional 3-character branch."
    return None


LOCAL_CODE_RULES = {  # country -> (label, regex)
    "GB": ("Sort code", r"\d{6}"), "AU": ("BSB", r"\d{6}"), "IN": ("IFSC", r"[A-Z]{4}0[A-Z0-9]{6}"), "MX": ("CLABE", r"\d{18}"),
    "CA": ("Transit number", r"\d{5}-?\d{3}|\d{8,9}"), "CN": ("CNAPS code", r"\d{12}"), "JP": ("Zengin code", r"\d{7}"),
    "SG": ("Bank code", r"\d{7}"), "CH": ("Clearing number", r"\d{3,5}"),
}


def local_code_valid(country: str, code: str) -> tuple[bool, str | None]:
    rule = LOCAL_CODE_RULES.get(country)
    if not rule:
        return True, None
    ok = bool(re.fullmatch(rule[1], code or ""))
    return ok, None if ok else f"{rule[0]} for {country} is not in the expected format."
