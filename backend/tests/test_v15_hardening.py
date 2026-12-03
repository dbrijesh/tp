"""Phase 14 hardening: every endpoint declares its access rule, tenant isolation across modules, index use on hot queries, security headers."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.routing import APIRoute

from app.core.deps import Require
from tests.conftest import TEST_DB, login

pytestmark = pytest.mark.asyncio

# Endpoints that are intentionally reachable without a portal session. Everything else must carry a Require(...) dependency.
PUBLIC_PREFIXES = ("/api/v1/auth/", "/api/v1/dev/", "/api/v1/open/", "/api/v1/meta/")
PUBLIC_EXACT = {"/api/v1/calendars", "/api/v1/cutoffs"}


def _calls(dep, seen=None):  # noqa: ANN001, ANN202
    seen = seen if seen is not None else []
    for d in dep.dependencies:
        seen.append(d.call)
        _calls(d, seen)
    return seen


def test_every_endpoint_has_an_access_rule():
    missing = []
    n = 0
    from app.api import all_routers

    routes = [(rt, r) for rt in all_routers() for r in rt.routes if isinstance(r, APIRoute)]
    for _rt, r0 in routes:
        r = type("R", (), {"path": "/api/v1" + r0.path, "methods": r0.methods, "dependant": r0.dependant})
        n += 1
        calls = _calls(r.dependant)
        if any(isinstance(c, Require) for c in calls):
            continue
        if r.path.startswith(PUBLIC_PREFIXES) or r.path in PUBLIC_EXACT:
            continue
        # the open API authenticates with an OAuth client token and checks scopes through its own dependency
        if any(getattr(c, "__qualname__", "").startswith("scoped.") for c in calls):
            continue
        missing.append(f"{sorted(r.methods)} {r.path}")
    assert n > 400, n
    assert not missing, "Endpoints without require(): " + "; ".join(missing)


def test_public_prefixes_do_not_hide_state_changing_portal_routes():
    """Anything under the public prefixes that changes data must be one of the known sign-in or simulator routes."""
    from app.api import all_routers

    allowed_post = ("/auth/", "/dev/", "/open/", "/meta/")
    for rt in all_routers():
        for r in rt.routes:
            if isinstance(r, APIRoute) and ("/api/v1" + r.path).startswith(PUBLIC_PREFIXES) and ({"POST", "PUT", "DELETE", "PATCH"} & r.methods):
                assert any(a in r.path for a in allowed_post), r.path


async def test_security_headers_and_no_store(app_client):
    r = await app_client.get("/meta/version")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY" and r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store" and r.headers["x-trace-id"]


async def test_tenant_isolation_across_modules(app_client):
    """Collect object IDs as Northwind, then ask for them as Greenfield: nothing may be visible."""
    nw = await login(app_client, "northwind", "treasurer1")
    gf = await login(app_client, "greenfield", "treasurer1")
    ids: dict[str, str] = {}

    async def first(label, method, url, body=None, key="items"):  # noqa: ANN001, ANN202
        r = await (app_client.post(url, headers=nw, json=body or {}) if method == "POST" else app_client.get(url, headers=nw))
        if r.status_code == 200 and r.json().get(key):
            ids[label] = r.json()[key][0]["id"]

    await first("account", "POST", "/accounts/search", {"limit": 1})
    await first("payment", "POST", "/payments/search", {"limit": 1})
    await first("payee", "GET", "/payees?limit=1")
    await first("transaction", "POST", "/transactions/search", {"limit": 1})
    await first("statement", "GET", "/statements?limit=1")
    await first("document", "GET", "/documents?limit=1")
    await first("loan", "GET", "/loans")
    await first("card", "GET", "/cards")
    await first("lockbox_batch", "GET", "/lockbox/batches?limit=1")
    await first("check_issue", "GET", "/check-issues?limit=1")
    await first("thread", "GET", "/messages?limit=1")
    await first("service_request", "GET", "/service-requests")
    await first("fraud_case", "GET", "/fraud/cases")
    await first("virtual_account", "GET", "/virtual-accounts")
    await first("template", "GET", "/payment-templates")
    await first("dashboard", "GET", "/dashboards")
    assert len(ids) >= 12, ids
    probes = {"account": "/accounts/{}", "payment": "/payments/{}", "payee": "/payees/{}", "transaction": "/transactions/{}", "statement": "/statements/{}/pdf", "document": "/documents/{}", "loan": "/loans/{}",
              "card": "/cards/{}/transactions", "lockbox_batch": "/lockbox/batches/{}", "thread": "/messages/{}", "service_request": "/service-requests/{}", "fraud_case": "/fraud/cases/{}"}
    leaks = []
    for label, tpl in probes.items():
        if label in ids:
            r = await app_client.get(tpl.format(ids[label]), headers=gf)
            if r.status_code not in (403, 404):
                leaks.append((label, r.status_code))
    assert not leaks, leaks
    # list endpoints never return another company's rows
    gf_ids = {(await app_client.post("/payments/search", headers=gf, json={"limit": 200})).json()["items"][i]["id"] for i in range(5)}
    assert ids["payment"] not in gf_ids
    pay = (await app_client.post("/payments/search", headers=gf, json={"limit": 500})).json()["items"]
    assert pay and all(p["id"] != ids["payment"] for p in pay)
    # mutating another company's object is refused
    assert (await app_client.post(f"/payments/{ids['payment']}/cancel", headers=gf, json={})).status_code in (403, 404)
    assert (await app_client.post(f"/lockbox/items/{ids['lockbox_batch']}/decision", headers=gf, json={"decision": "apply"})).status_code in (403, 404)


def test_hot_queries_use_indexes():
    """EXPLAIN QUERY PLAN: no full scans on the big tables for the queries the UI runs constantly."""
    con = sqlite3.connect(TEST_DB)
    cases = {
        "transactions by account and date": "SELECT id FROM \"transaction\" WHERE account_id = 'x' AND posted_date >= '2026-01-01' AND posted_date <= '2026-02-01' ORDER BY posted_date DESC LIMIT 50",
        "transactions by company and date": "SELECT id FROM \"transaction\" WHERE company_id = 'x' AND posted_date >= '2026-01-01' ORDER BY posted_date DESC LIMIT 50",
        "payments by company and status": "SELECT id FROM payment WHERE company_id = 'x' AND status = 'ON_HOLD' ORDER BY updated_at DESC LIMIT 50",
        "payment by reference": "SELECT id FROM payment WHERE reference = 'PAY-2026-000001'",
        "alerts for a user": "SELECT id FROM alert WHERE user_id = 'x' ORDER BY created_at DESC LIMIT 50",
        "audit by company": "SELECT id FROM audit_event WHERE company_id = 'x' ORDER BY seq DESC LIMIT 50",
        "balance snapshots": "SELECT amount FROM balance_snapshot WHERE account_id = 'x' AND as_of >= '2026-01-01' AND balance_type_code = '015'",
        "statements by account": "SELECT id FROM statement WHERE account_id = 'x' ORDER BY period_end DESC",
        "positive pay exceptions": "SELECT id FROM pp_exception WHERE company_id = 'x' AND status = 'open'",
        "accounts by company": "SELECT id FROM account WHERE company_id = 'x' AND status = 'open'",
    }
    bad = {}
    for name, sql in cases.items():
        plan = " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql))
        if "SCAN" in plan and "USING" not in plan.split("SCAN", 1)[1].split("|")[0]:
            bad[name] = plan
    assert not bad, bad
