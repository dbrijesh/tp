"""Developer smoke script against a running server (python tests/smoke.py). Not part of pytest."""
import sys
import time

import httpx
import pyotp

from app.core import security

c = httpx.Client(base_url="http://localhost:8000/api/v1", timeout=60)


def login(company, user):
    r = c.post("/auth/login", json={"company_id": company, "login_id": user, "password": "Demo!2026pass", "fp": "smoke"})
    r = c.post("/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": pyotp.TOTP(security.deterministic_totp_secret(f"{company}:{user}")).now()})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def timed(label, fn):
    t = time.time()
    r = fn()
    print(f"{label}: {r.status_code} {time.time() - t:.2f}s", (r.text[:200] if r.status_code >= 400 else ""))
    return r


h = login("northwind", "treasurer1")
r = timed("accounts search", lambda: c.post("/accounts/search", headers=h, json={"limit": 50}))
d = r.json()
print(" total", d["total"], "base ledger", d["totals"]["base_current_ledger"], "ccys", len(d["totals"]["by_currency"]))
r = timed("accounts grouped by entity", lambda: c.post("/accounts/search", headers=h, json={"group_by": "legal_entity", "limit": 2000, "include_items": False}))
print(" groups", len(r.json()["groups"]))
r = timed("txn search", lambda: c.post("/transactions/search", headers=h, json={"filters": {"date": {"preset": "last_30_days"}}, "limit": 100, "with_total": True}))
print(" items", len(r.json()["items"]), "total", r.json().get("total"))
r = timed("txn totals", lambda: c.post("/transactions/totals", headers=h, json={"filters": {"date": {"preset": "last_30_days"}}, "group_by": "rail"}))
print(" count", r.json()["count"], "groups", len(r.json()["groups"]))
r = timed("txn 7y", lambda: c.post("/transactions/search", headers=h, json={"filters": {"date": {"preset": "last_7_years"}}, "limit": 50, "with_total": True}))
print(" total", r.json().get("total"))
r = timed("txn fts", lambda: c.post("/transactions/search", headers=h, json={"filters": {"q": "payroll"}, "limit": 10}))
print(" items", len(r.json()["items"]))
r = timed("txn fuzzy", lambda: c.post("/transactions/search", headers=h, json={"filters": {"counterparty": "Apex Industrial Suply"}, "limit": 10}))
print(" items", len(r.json()["items"]))
sys.exit(0)
