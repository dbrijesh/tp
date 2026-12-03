"""Phase 2 acceptance: ACCT-*, TXN-*, date options (5.5), 7-year uncapped search, saved searches, tenant isolation."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.core import registries as R
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def tm(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def count(client, h, filters, **extra):
    r = await client.post("/transactions/search", headers=h, json={"filters": filters, "limit": 50, "with_total": True, **extra})
    assert r.status_code == 200, (filters, r.text)
    return r.json()["total"]


async def test_accounts_overview_and_totals(app_client, tm):
    r = await app_client.post("/accounts/search", headers=tm, json={"limit": 2000})
    d = r.json()
    assert r.status_code == 200 and d["total"] > 100
    assert d["totals"]["count"] == d["total"]
    assert Decimal(d["totals"]["base_current_ledger"]) != 0


async def test_account_grouping_subtotals_sum_to_grand_total(app_client, tm):
    for gb in R.ACCOUNT_GROUP_BY:
        r = await app_client.post("/accounts/search", headers=tm, json={"group_by": gb, "limit": 2000, "include_items": False})
        assert r.status_code == 200, (gb, r.text)
        d = r.json()
        assert d["groups"], gb
        if gb not in ("account_group", "book"):  # many-to-many groupings can legitimately double count
            assert sum(Decimal(g["base_current_ledger"]) for g in d["groups"]) == Decimal(d["totals"]["base_current_ledger"]), gb


async def test_every_account_filter_works(app_client, tm):
    base = (await app_client.post("/accounts/search", headers=tm, json={"limit": 2000})).json()
    sample = base["items"][0]
    filters = [{"account_types": ["demand_deposit"]}, {"account_subtypes": ["operating"]}, {"legal_entity_ids": [sample["legal_entity_id"]]}, {"currencies": ["EUR"]},
               {"countries": ["DE"]}, {"statuses": ["open"]}, {"roles": ["master"]}, {"services": ["positive_pay"]}, {"overdrawn": True}, {"interest_bearing": True},
               {"opened": {"from": "2015-01-01", "to": "2024-12-31"}}, {"last_activity": {"from": "2026-01-01"}}, {"authority": "pay"}, {"q": "Operating"}, {"tags": ["cda"]},
               {"balance_ranges": {"current_available": {"min": "1000000"}}}, {"banks": ["Transatlantic Bank"]}, {"below_target": True}]
    for f in filters:
        r = await app_client.post("/accounts/search", headers=tm, json={"filters": f, "limit": 5})
        assert r.status_code == 200, (f, r.text)
        assert r.json()["total"] >= 1, f"filter {f} returned nothing"


async def test_account_views(app_client, tm):
    for path in ("/accounts/views/tree", "/accounts/views/currency-summary", "/accounts/views/structure-map"):
        r = await app_client.get(path, headers=tm)
        assert r.status_code == 200, (path, r.text)
    for path in ("/accounts/views/balance-matrix?days=10", "/accounts/views/day-compare", "/accounts/views/exceptions"):
        r = await app_client.post(path, headers=tm, json={"limit": 100})
        assert r.status_code == 200, (path, r.text)
    assert (await app_client.post("/accounts/views/exceptions", headers=tm, json={})).json()["total"] > 0


async def test_account_detail_balances_history_and_mask(app_client, tm):
    a = (await app_client.post("/accounts/search", headers=tm, json={"filters": {"account_subtypes": ["operating"]}, "limit": 1})).json()["items"][0]
    d = (await app_client.get(f"/accounts/{a['id']}", headers=tm)).json()
    assert d["number_masked"].startswith("••••") and "account_number" not in d
    bal = (await app_client.get(f"/accounts/{a['id']}/balances", headers=tm)).json()
    assert len(bal["items"]) == len(R.BALANCE_TYPES) and all("bai_code" in i for i in bal["items"])
    h = (await app_client.get(f"/accounts/{a['id']}/balance-history?preset=last_90_days", headers=tm)).json()
    assert h["count"] > 30
    h7 = (await app_client.get(f"/accounts/{a['id']}/balance-history?preset=last_7_years&granularity=monthly", headers=tm)).json()
    assert h7["count"] > 12
    # reveal requires entitlement (treasury manager does not hold it) - and is audited for those who do
    assert (await app_client.post(f"/accounts/{a['id']}/reveal-number", headers=tm)).status_code == 403
    for mode in ("current", "prior"):
        assert (await app_client.get(f"/accounts/{a['id']}/day-report?mode={mode}", headers=tm)).status_code == 200


async def test_refresh(app_client, tm):
    ids = [i["id"] for i in (await app_client.post("/accounts/search", headers=tm, json={"limit": 3})).json()["items"]]
    r = await app_client.post("/accounts/refresh", headers=tm, json={"account_ids": ids})
    assert r.status_code == 200 and r.json()["refreshed"] == 3 and r.json()["source"] == "core"


async def test_all_date_presets_resolve(app_client, tm):
    for key, _ in R.RELATIVE_PRESETS + R.FORWARD_PRESETS:
        if key == "custom_future":
            continue
        r = await app_client.post("/transactions/search", headers=tm, json={"filters": {"date": {"preset": key}}, "limit": 5})
        assert r.status_code == 200, (key, r.text)
    for d in ({"preset": "single_date", "from": "2026-09-30"}, {"preset": "month", "month": "2026-08"}, {"preset": "quarter", "quarter": "2026-Q2"},
              {"preset": "year", "year": 2025}, {"from": "2026-01-01", "to": "2026-03-31"}, {"preset": "statement_period", "month": "2026-07"}):
        assert (await app_client.post("/transactions/search", headers=tm, json={"filters": {"date": d}, "limit": 5})).status_code == 200, d
    # alternative date fields
    for field, _ in R.DATE_FIELDS["transactions"]:
        assert (await app_client.post("/transactions/search", headers=tm, json={"filters": {"date": {"field": field, "preset": "last_90_days"}}, "limit": 5})).status_code == 200, field


async def test_range_limit_is_seven_years(app_client, tm):
    r = await app_client.post("/transactions/search", headers=tm, json={"filters": {"date": {"from": "2010-01-01", "to": "2011-01-01"}}})
    assert r.status_code == 422 and "7 years" in r.json()["error"]["message"]


async def test_seven_year_search_uncapped_and_paginated(app_client, tm):
    f = {"date": {"preset": "last_7_years"}}
    total = await count(app_client, tm, f)
    assert total > 1000
    first = (await app_client.post("/transactions/search", headers=tm, json={"filters": f, "limit": 50, "sort": [{"col": "posted_date", "dir": "asc"}]})).json()["items"][0]
    assert first["posted_date"] < "2025-06-01"  # reaches back beyond the dense 13 months
    # walk every page of a mid-size set with the cursor: no cap, no duplicates
    f2 = {"rails": ["wire"], "date": {"preset": "last_7_years"}}
    expected = await count(app_client, tm, f2)
    seen, cursor = set(), None
    while True:
        d = (await app_client.post("/transactions/search", headers=tm, json={"filters": f2, "limit": 500, "cursor": cursor})).json()
        for it in d["items"]:
            assert it["id"] not in seen
            seen.add(it["id"])
        cursor = d["next_cursor"]
        if not cursor:
            break
    assert len(seen) == expected and expected > 500


async def test_every_txn_filter_value_returns_data(app_client, tm):
    """Acceptance 16.2: every filter in TXN-11 returns seeded results."""
    misses = []
    for group in R.TXN_FILTER_CATALOGUE:
        for f in group["filters"]:
            if f.get("options"):
                for opt in f["options"]:
                    if f["type"] in ("select",) and f["key"] in ("dc",):
                        val = opt
                    elif f["type"] == "select":
                        val = opt if opt not in ("true", "false") else opt
                    elif f["type"] == "multi":
                        val = [opt]
                    else:
                        continue
                    if f["key"] == "same_day" and opt in ("true", "false"):
                        val = opt
                    n = await count(app_client, tm, {f["key"]: val, "date": {"preset": "last_7_years"}})
                    if n == 0:
                        misses.append((f["key"], opt))
    assert not misses, misses
    # bai2 codes (full code list) and account-attribute scope filters
    miss = []
    for code in R.BAI2_CODES:
        if await count(app_client, tm, {"bai_codes": [code], "date": {"preset": "last_7_years"}}) == 0:
            miss.append(code)
    assert not miss, miss
    for g in R.BAI2_GROUPS:
        assert await count(app_client, tm, {"bai_groups": [g]}) > 0, g
    for st in R.TXN_STATUSES:
        assert await count(app_client, tm, {"statuses": [st]}) > 0, st
    for v in ({"wire_types": ["drawdown"]}, {"instant_types": ["rfp_payment"]}, {"addenda_types": ["TXP"]}, {"addenda_types": ["DED"]}, {"addenda_types": ["none"]},
              {"same_day": "true"}, {"round_only": True}, {"has_image": True}, {"stop_hit": True}, {"pp_status": ["exception_paid"]}, {"reconciled": True}, {"reconciled": False},
              {"has_note": True}, {"flagged": True}, {"dispute_open": True}, {"matched_invoice": True}, {"risk_bands": ["critical"]}, {"originated_in_portal": True},
              {"check_from": "70000", "check_to": "70029"}, {"tag": "capex"}, {"q": "lockbox"}, {"remittance": "INV"}, {"addenda": "TXP"}, {"counterparty": "Apex Industrial"},
              {"originator": "PAYROLL"}, {"counterparty_country": "DE"}, {"amount_min": "100000"}, {"amount_gt": "5000", "amount_lt": "6000"}, {"dc": "D"}, {"currencies": ["EUR"]},
              {"countries": ["GB"]}, {"banks": ["Transatlantic Bank"]}, {"account_types": ["credit"]}, {"account_subtypes": ["cda"]}, {"source_formats": ["camt054"]},
              {"ach_company_id": "1550000001"}, {"batch_number": "0"}, {"bank_ref": "B"}, {"trace_number": "0210"}, {"deposit_ticket": "DT"}, {"lockbox_number": "LB"}):
        assert await count(app_client, tm, {**v, "date": {"preset": "last_7_years"}}) > 0, v


async def test_pending_posted_tabs_and_chips(app_client, tm):
    assert await count(app_client, tm, {"chips": ["pending"]}) > 0
    for chip, _ in R.TXN_QUICK_CHIPS:
        assert await count(app_client, tm, {"chips": [chip], "chip_over_amount": "50000"}) >= 0


async def test_totals_match_count_and_groups(app_client, tm):
    f = {"date": {"preset": "last_90_days"}, "currencies": ["USD"]}
    tot = (await app_client.post("/transactions/totals", headers=tm, json={"filters": f, "group_by": "date"})).json()
    n = await count(app_client, tm, f)
    assert tot["count"] == n
    assert sum(g["count"] for g in tot["groups"]) == n
    assert Decimal(tot["net_base"]) == Decimal(tot["credit_total_base"]) - Decimal(tot["debit_total_base"])
    for gb in ("account", "bai", "counterparty", "rail", "sec", "status"):
        assert (await app_client.post("/transactions/totals", headers=tm, json={"filters": f, "group_by": gb})).status_code == 200


async def test_transaction_views_support_endpoints(app_client, tm):
    a = (await app_client.post("/accounts/search", headers=tm, json={"filters": {"account_subtypes": ["operating"]}, "limit": 1})).json()["items"][0]
    f = {"account_ids": [a["id"]], "date": {"preset": "last_30_days"}}
    for kind in ("flow", "top_counterparties", "rail_mix", "heatmap"):
        assert (await app_client.post("/transactions/analytics", headers=tm, json={"filters": f, "kind": kind})).status_code == 200, kind
    st = (await app_client.get(f"/transactions/statement?account_id={a['id']}&preset=last_month", headers=tm)).json()
    assert "opening_balance" in st and st["count"] >= 0
    if st["lines"]:
        last = st["lines"][-1]
        assert Decimal(last["running_ledger"]) == Decimal(st["closing_balance"])
    cur = await app_client.post("/transactions/search", headers=tm, json={"filters": {"account_ids": [a["id"]]}, "limit": 20, "running_balance": True})
    items = cur.json()["items"]
    bal = Decimal((await app_client.get(f"/accounts/{a['id']}/balances", headers=tm)).json()["items"][2]["amount"])  # current ledger
    assert Decimal(items[0]["running_ledger"]) <= bal + Decimal("0.0001") or items[0]["status"] not in ("posted", "float", "returned")
    gaps = await app_client.get(f"/transactions/checks/serial-gaps?account_id={a['id']}", headers=tm)
    assert gaps.status_code == 200


async def test_transaction_detail_image_notes_tags_reconcile_dispute(app_client, tm):
    d = (await app_client.post("/transactions/search", headers=tm, json={"filters": {"has_image": True, "rails": ["check_paid"]}, "limit": 1})).json()["items"][0]
    det = (await app_client.get(f"/transactions/{d['id']}", headers=tm)).json()
    assert det["bai"]["description"] and det["account_detail"]["last4"]
    img = await app_client.get(f"/transactions/{d['id']}/images?side=front", headers=tm)
    assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content[:4] == b"\x89PNG"
    assert (await app_client.get(f"/transactions/{d['id']}/images?side=back", headers=tm)).status_code == 200
    r = await app_client.post(f"/transactions/{d['id']}/notes", headers=tm, json={"body": "Checked against PO"})
    assert r.status_code == 200
    r = await app_client.post("/transactions/tags", headers=tm, json={"transaction_ids": [d["id"]], "add": ["unit-test"], "note": "bulk note"})
    assert r.json()["updated"] == 1
    assert await count(app_client, tm, {"tag": "unit-test"}) == 1
    r = await app_client.post("/transactions/reconcile", headers=tm, json={"transaction_ids": [d["id"]], "reconciled": True})
    assert r.json()["updated"] == 1
    # select-all via filters (no row cap)
    r = await app_client.post("/transactions/reconcile", headers=tm, json={"select_filters": {"tag": "unit-test"}, "reconciled": False})
    assert r.json()["updated"] == 1
    r = await app_client.post(f"/transactions/{d['id']}/dispute", headers=tm, json={"reason": "Amount does not match invoice"})
    assert r.status_code == 200 and r.json()["reference"].startswith("SR-") and r.json()["crm_case"].startswith("CS-")


async def test_erp_reconciliation_match(app_client, tm):
    t = (await app_client.post("/transactions/search", headers=tm, json={"filters": {"reconciled": False, "statuses": ["posted"], "dc": "C", "rails": ["ach"]}, "limit": 1})).json()["items"][0]
    csv_body = f"reference,amount,date\nINV-1,{t['amount']},{t['posted_date']}\nINV-2,not-a-number,2026-01-01\n"
    r = await app_client.post("/transactions/reconcile/match", headers=tm, files={"file": ("erp.csv", csv_body, "text/csv")})
    assert r.status_code == 200 and r.json()["matched"] == 1 and r.json()["suggestions"][0]["confidence"] >= 60 and len(r.json()["unmatched"]) == 1


async def test_saved_searches_and_views(app_client, tm):
    body = {"screen": "transactions", "name": "Big wires last 30 days", "filters": {"rails": ["wire"], "amount_min": "100000", "date": {"preset": "last_30_days"}}, "shared": True}
    r = await app_client.post("/saved-searches", headers=tm, json=body)
    assert r.status_code == 200
    h2 = await login(app_client, "northwind", "viewer1")
    items = (await app_client.get("/saved-searches?screen=transactions", headers=h2)).json()["items"]
    mine = next(i for i in items if i["name"] == body["name"])
    assert mine["filters_json"]["date"]["preset"] == "last_30_days"  # preset stored by name so it stays relative
    r = await app_client.post("/transactions/search", headers=h2, json={"filters": mine["filters_json"], "limit": 5, "with_total": True})
    assert r.status_code == 200
    v = await app_client.put("/saved-views", headers=tm, json={"screen": "transactions", "name": "default", "config": {"columns": ["posted_date", "amount"], "density": "compact"}})
    assert v.status_code == 200
    assert (await app_client.get("/saved-views?screen=transactions", headers=tm)).json()["items"][0]["config_json"]["density"] == "compact"


async def test_export_job_csv_and_xlsx(app_client, tm):
    import asyncio

    for fmt in ("csv", "xlsx", "json"):
        r = await app_client.post("/export-jobs", headers=tm, json={"source": "transactions", "format": fmt, "filters": {"date": {"preset": "last_30_days"}, "rails": ["wire"]},
                                                                    "options": {"group_by": "date", "subtotals": True, "include_bai": True}})
        assert r.status_code == 200, r.text
        jid = r.json()["id"]
        for _ in range(100):
            j = (await app_client.get(f"/export-jobs/{jid}", headers=tm)).json()
            if j["status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.2)
        assert j["status"] == "done", j
        dl = await app_client.get(f"/export-jobs/{jid}/download", headers=tm)
        assert dl.status_code == 200 and len(dl.content) > 100
    r = await app_client.post("/export-jobs", headers=tm, json={"source": "accounts", "format": "csv", "filters": {}})
    assert r.status_code == 200


async def test_tenant_isolation(app_client, tm):
    nw_txn = (await app_client.post("/transactions/search", headers=tm, json={"limit": 1})).json()["items"][0]
    nw_acct = (await app_client.post("/accounts/search", headers=tm, json={"limit": 1})).json()["items"][0]
    gf = await login(app_client, "greenfield", "treasurer1")
    assert (await app_client.get(f"/transactions/{nw_txn['id']}", headers=gf)).status_code == 404
    assert (await app_client.get(f"/accounts/{nw_acct['id']}", headers=gf)).status_code == 404
    r = await app_client.post("/transactions/search", headers=gf, json={"filters": {"account_ids": [nw_acct["id"]]}, "with_total": True})
    assert r.json()["total"] == 0
    r = await app_client.post("/accounts/search", headers=gf, json={"filters": {"account_ids": [nw_acct["id"]]}})
    assert r.json()["total"] == 0
    # subsidiary users only see their own company, parent sees the whole hierarchy
    sub = await login(app_client, "northwind-mfg", "treasurer1")
    sub_total = (await app_client.post("/accounts/search", headers=sub, json={"limit": 1})).json()["total"]
    parent_total = (await app_client.post("/accounts/search", headers=tm, json={"limit": 1})).json()["total"]
    assert 0 < sub_total < parent_total


async def test_account_level_authority_restricts_view(app_client):
    """viewer2 is limited to the EMEA book via account-level authority (note 37)."""
    h = await login(app_client, "northwind", "viewer2")
    d = (await app_client.post("/accounts/search", headers=h, json={"limit": 2000})).json()
    assert 0 < d["total"] < 100
    assert {i["country"] for i in d["items"]} <= {"DE", "GB"}
    tx = (await app_client.post("/transactions/search", headers=h, json={"limit": 50, "with_total": True})).json()
    assert tx["total"] > 0


async def test_unknown_filter_rejected(app_client, tm):
    r = await app_client.post("/transactions/search", headers=tm, json={"filters": {"nonsense": 1}})
    assert r.status_code == 422
