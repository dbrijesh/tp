"""Simulated external providers for KYB (SAM-143..146): business registry (FI-146), ownership (FI-147), sanctions list (FI-148), TIN matching (FI-149), e-sign (FI-150).
Everything is deterministic from the input so demos and tests repeat. Magic values let a demo force each outcome; they are listed in docs/DEMO_ONBOARDING.md."""
from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta

from rapidfuzz import fuzz

SANCTIONS_LIST = [  # demo_sdn: invented names only
    {"name": "Volkov Maritime Holdings", "dob": None, "country": "RU"},
    {"name": "Hassan Al Rahmani", "dob": "1971-03-14", "country": "SY"},
    {"name": "Silvercrest Trading FZE", "dob": None, "country": "AE"},
    {"name": "Dmitri Kozlenko", "dob": "1965-11-02", "country": "BY"},
    {"name": "Orion Petrochemicals Ltd", "dob": None, "country": "IR"},
]
SUFFIXES = re.compile(r"\b(llc|inc|incorporated|corp|corporation|co|company|ltd|limited|lp|llp|pllc|the)\b\.?", re.I)


def norm(name: str) -> str:
    return re.sub(r"\s+", " ", SUFFIXES.sub("", re.sub(r"[^\w\s]", " ", name or "")).strip().lower())


def _h(s: str) -> int:
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


# ---- registry -----------------------------------------------------------------------------------------------------------------------------
def registry_lookup(name: str, state: str, file_number: str | None = None) -> dict:
    """Magic words in the name: 'dissolved', 'suspended' set the status; 'mismatch' returns a different registered name; names under 3 letters are not found."""
    n = norm(name)
    if len(n) < 3:
        return {"found": False}
    low = (name or "").lower()
    status = "dissolved" if "dissolved" in low else "suspended" if "suspended" in low else "active"
    registered = (name + " Holdings") if "mismatch" in low else name
    age_days = 150 if "newco" in low else 400 + _h(n) % 4000
    formed = date.today() - timedelta(days=age_days)
    return {"found": True, "registered_name": registered, "status": status, "state": (state or "DE").upper(), "file_number": file_number or f"{_h(n) % 9000000 + 1000000}",
            "formation_date": formed.isoformat(), "registered_agent": "Corporate Agents of " + (state or "DE").upper(), "officers": [{"name": "Officer " + n.split(" ")[0].title(), "title": "Manager"}]}


def name_matches(a: str, b: str) -> bool:
    return fuzz.token_sort_ratio(norm(a), norm(b)) >= 90


# ---- ownership ----------------------------------------------------------------------------------------------------------------------------
def ownership_lookup(name: str, state: str) -> dict:
    """The provider's view of who owns the business. 'splitowners' in the name returns two 50% owners; otherwise one 100% owner named after the business."""
    n = norm(name)
    if "splitowners" in (name or "").lower():
        return {"owners": [{"name": "Alex Moran", "pct": 50}, {"name": "Priya Raman", "pct": 50}]}
    return {"owners": [{"name": "Owner of " + n.title(), "pct": 100}]}


# ---- sanctions ----------------------------------------------------------------------------------------------------------------------------
def sanctions_screen(name: str, dob: str | None = None, country: str | None = None) -> list[dict]:
    """Fuzzy name match with token sort ratio, then dob and country (SAM-145). Returns every list entry at 85 or more; a matching dob adds 10, a matching country 5."""
    hits = []
    n = norm(name)
    for e in SANCTIONS_LIST:
        score = fuzz.token_sort_ratio(n, norm(e["name"]))
        if score < 80:
            continue
        if dob and e["dob"] and dob == e["dob"]:
            score = min(100, score + 10)
        if country and country.upper() == e["country"]:
            score = min(100, score + 5)
        if score >= 85:
            hits.append({"list_entry": e["name"], "score": int(score), "list": "demo_sdn"})
    return hits


# ---- TIN match ----------------------------------------------------------------------------------------------------------------------------
def tin_match(name: str, ein: str) -> str:
    """match | no_match | not_issued | invalid. 00-0000000 or a wrong shape is invalid, 99- is not issued, 98- is no match; anything else matches."""
    digits = re.sub(r"\D", "", ein or "")
    if len(digits) != 9 or digits == "0" * 9:
        return "invalid"
    if digits.startswith("99"):
        return "not_issued"
    if digits.startswith("98") or "nomatch" in (name or "").lower():
        return "no_match"
    return "match"


# ---- e-sign -------------------------------------------------------------------------------------------------------------------------------
def envelope_certificate(ref: str, signers: list[dict]) -> str:
    return hashlib.sha256((ref + "|" + "|".join(f"{s['name']}:{s['status']}" for s in signers)).encode()).hexdigest()
