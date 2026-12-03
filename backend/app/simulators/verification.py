"""Account verification simulator (PAYEE-04): returns match / close_match / no_match deterministically from payee data,
with a seeded mismatch list ("confirmation of payee" style)."""
from __future__ import annotations

import hashlib

from rapidfuzz import fuzz

MISMATCH_NAMES = {"mismatch", "smyth holdings", "acme fraud", "northgate imports"}
CLOSED_SUFFIX = "0000"


def verify(name: str, account_number: str | None, routing_or_bic: str | None = None) -> dict:
    n = (name or "").strip().lower()
    acct = account_number or ""
    h = int(hashlib.sha256(f"{n}|{acct}".encode()).hexdigest(), 16)
    registered = name
    result, reason = "match", None
    if any(m in n for m in MISMATCH_NAMES):
        result, reason, registered = "no_match", "Name does not match the account holder.", "Different Holder LLC"
    elif acct.endswith(CLOSED_SUFFIX) and acct:
        result, reason = "no_match", "Account is closed or unknown (AC04)."
    elif h % 23 == 0:
        result, reason, registered = "no_match", "Name does not match the account holder.", name.split()[0] + " Trading Co"
    elif h % 7 == 0:
        result, reason = "close_match", "Name is close to the registered name."
        registered = name.replace(" Inc", " Incorporated").replace(" LLC", " L.L.C.").replace("Co", "Company") if any(x in name for x in (" Inc", " LLC", "Co")) else name + " Ltd"
    score = int(fuzz.token_set_ratio(n, registered.lower())) if result != "match" else 100
    return {"result": result, "name_score": score, "registered_name": registered if result != "match" else name, "reason": reason, "account_status": "closed" if reason and "closed" in reason else "open"}
