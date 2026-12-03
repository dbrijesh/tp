"""Phase 10: report library, builder, schedules, statements, documents, export formats, file exchange, open API, ERP (RPT-*, INT-*)."""
from __future__ import annotations

import asyncio
import io
import zipfile

import httpx
import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_library_every_report_both_variants_with_header(app_client, h):
    lib = (await app_client.get("/reports/library", headers=h)).json()["items"]
    assert len(lib) >= 17
    admin = await login(app_client, "northwind", "admin1")
    for r in lib:
        hh = h
        for v in ("summary", "detailed"):
            res = await app_client.post("/reports/run", headers=hh, json={"key": r["key"], "variant": v, "params": {}, "save": False})
            if res.status_code == 403:
                res = await app_client.post("/reports/run", headers=admin, json={"key": r["key"], "variant": v, "params": {}, "save": False})
            assert res.status_code == 200, (r["key"], v, res.text)
            body = res.json()["result"]
            assert body["columns"] and "rows" in body and body["header"]["generated_at"] and body["header"]["user"], (r["key"], v)
    assert (await app_client.post("/reports/run", headers=h, json={"key": "transaction_detail", "variant": "summary", "params": {"date_from": "2026-12-01", "date_to": "2026-01-01"}})).status_code == 422


async def test_builder_saved_definition_share_and_schedule(app_client, h):
    src = (await app_client.get("/reports/builder/sources", headers=h)).json()["sources"]
    assert {"transactions", "payments", "balances", "positive_pay"} <= set(src)
    cfg = {"source": "payments", "columns": ["reference", "rail", "status", "amount"], "filters": {"status": ["COMPLETED"]}, "group_by": "rail", "totals": True}
    r = (await app_client.post("/reports/builder/run", headers=h, json=cfg)).json()
    assert r["grouped_by"] == "rail" and r["rows"] and r["header"]["report"].startswith("Custom")
    flat = (await app_client.post("/reports/builder/run", headers=h, json={**cfg, "group_by": None, "limit": 50, "sort": "amount", "sort_dir": "desc"})).json()
    amts = [float(x["amount"]) for x in flat["rows"]]
    assert amts == sorted(amts, reverse=True)
    assert (await app_client.post("/reports/builder/run", headers=h, json={"source": "payments", "columns": ["secret"]})).status_code == 422
    assert (await app_client.post("/reports/builder/run", headers=h, json={"source": "payments", "columns": ["reference"], "filters": {"hacker": 1}})).status_code == 422
    d = (await app_client.post("/reports/definitions", headers=h, json={"name": "Completed by rail", "report_key": "custom", "config": cfg, "shared": False})).json()
    assert (await app_client.post("/reports/definitions", headers=h, json={"name": "completed BY rail", "report_key": "custom", "config": cfg})).status_code == 409
    other = await login(app_client, "northwind", "treasurer2")
    assert d["id"] not in [x["id"] for x in (await app_client.get("/reports/definitions", headers=other)).json()["items"]]
    assert (await app_client.post(f"/reports/definitions/{d['id']}/share", headers=h)).json()["shared"]
    assert d["id"] in [x["id"] for x in (await app_client.get("/reports/definitions", headers=other)).json()["items"]]
    assert (await app_client.delete(f"/reports/definitions/{d['id']}", headers=other)).status_code == 403
    assert (await app_client.post(f"/reports/definitions/{d['id']}/run", headers=other)).json()["result"]["rows"]
    # schedule and run it via the worker function; delivery lands in the portal inbox with an alert
    assert (await app_client.post("/reports/schedules", headers=h, json={"definition_id": d["id"], "frequency": "weekly", "delivery": {}})).status_code == 422
    sc = await app_client.post("/reports/schedules", headers=h, json={"definition_id": d["id"], "frequency": "daily", "time_of_day": "07:00", "delivery": {"portal": True, "email": True}, "format": "csv"})
    assert sc.status_code == 200, sc.text
    from datetime import timedelta

    from app.core.db import write_session
    from app.core.types import utcnow
    from app.domain.reports.router import run_due_schedules
    from app.models.platform import ReportSchedule

    async with write_session() as s:
        row = await s.get(ReportSchedule, sc.json()["id"])
        row.next_run_at = utcnow() - timedelta(minutes=1)
    async with write_session() as s:
        assert await run_due_schedules(s) >= 1
    runs = (await app_client.get("/reports/runs?unread=true", headers=h)).json()["items"]
    assert runs
    dl = await app_client.get(f"/reports/runs/{runs[0]['id']}/download?format=csv", headers=h)
    assert dl.status_code == 200 and "Rail" in dl.text
    assert (await app_client.get(f"/reports/runs/{runs[0]['id']}", headers=h)).json()["read_at"]
    pdf = await app_client.get(f"/reports/runs/{runs[0]['id']}/download?format=pdf", headers=h)
    assert pdf.content.startswith(b"%PDF")


async def test_statements_archive_zip_analysis_and_documents(app_client, h):
    st = (await app_client.get("/statements?limit=3", headers=h)).json()
    assert st["total"] > 0 and st["archive_years"] == 7
    ids = [x["id"] for x in st["items"]]
    pdf = await app_client.get(f"/statements/{ids[0]}/pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    z = await app_client.post("/statements/zip", headers=h, json={"ids": ids})
    assert z.status_code == 200 and len(zipfile.ZipFile(io.BytesIO(z.content)).namelist()) == len(ids)
    acct = st["items"][0]["account_id"]
    an = await app_client.post("/statements/analysis", headers=h, json={"account_id": acct, "month": "2026-08"})
    assert an.status_code == 200 and an.json()["kind"] == "analysis"
    assert (await app_client.post("/statements/analysis", headers=h, json={"account_id": acct, "month": "2026-13"})).status_code == 422
    docs = (await app_client.get("/documents?kind=advice", headers=h)).json()
    assert docs["total"] > 0 and all(d["kind"] == "advice" for d in docs["items"])
    d0 = docs["items"][0]
    one = (await app_client.get(f"/documents/{d0['id']}", headers=h)).json()
    assert one["read_at"] and one["body_text"]
    assert (await app_client.post(f"/documents/{d0['id']}/read?read=false", headers=h)).json()["read"] is False
    assert (await app_client.get(f"/documents/{d0['id']}/pdf", headers=h)).content.startswith(b"%PDF")
    assert (await app_client.get("/documents?q=Form%201099", headers=h)).json()["total"] >= 0
    assert (await app_client.get("/documents?unread=true", headers=h)).json()["items"]


async def _export(app_client, h, fmt, filters=None, source="transactions", options=None):
    r = await app_client.post("/export-jobs", headers=h, json={"source": source, "format": fmt, "filters": filters or {"date": {"preset": "last_30_days"}, "statuses": ["posted"], "rails": ["ach", "wire"]}, "options": options or {}})
    assert r.status_code == 200, r.text
    jid = r.json()["id"]
    for _ in range(100):
        j = (await app_client.get(f"/export-jobs/{jid}", headers=h)).json()
        if j["status"] in ("done", "failed"):
            break
        await asyncio.sleep(0.2)
    assert j["status"] == "done", j
    return await app_client.get(f"/export-jobs/{jid}/download", headers=h)


async def test_export_statement_formats_are_valid(app_client, h):
    from app.formats import bai2, iso20022, swift_mt

    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["operating"], "currencies": ["USD"], "statuses": ["open"]}, "limit": 1})).json()["items"][0]["id"]
    f = {"account_ids": [acct], "date": {"preset": "last_30_days"}, "statuses": ["posted"]}
    b = (await _export(app_client, h, "bai2", f)).text
    parsed = bai2.parse(b)
    assert parsed and b.startswith("01,")
    m = (await _export(app_client, h, "mt940", f)).text
    assert swift_mt.parse_mt940(m)
    assert ":28C:" in (await _export(app_client, h, "mt942", f)).text
    for kind in ("camt052", "camt053", "camt054"):
        x = (await _export(app_client, h, kind, f)).content
        assert iso20022.validate(x, f"{kind[:4]}.{kind[4:]}.001.08") == []
        assert iso20022.parse_camt(x)
    assert "<OFX>" in (await _export(app_client, h, "qbo", f)).text
    assert (await _export(app_client, h, "iif", f)).text.startswith("!TRNS")
    # report export through the same centre
    csv = await _export(app_client, h, "csv", {}, "report", {"report": "payment_activity", "variant": "summary"})
    assert "Payments" in csv.text
    meta = (await app_client.get("/export-meta", headers=h)).json()
    assert {x["key"] for x in meta["formats"]} >= {"csv", "xlsx", "pdf", "json", "bai2", "mt940", "mt942", "camt052", "camt053", "camt054", "qbo", "iif"}


async def test_file_exchange_upload_validation_and_outbound(app_client, h):
    files = (await app_client.get("/files?direction=in", headers=h)).json()
    assert files["total"] > 0 and "partially_rejected" in files["statuses"]
    acct = (await app_client.post("/accounts/search", headers=h, json={"filters": {"account_subtypes": ["disbursement"], "services": ["positive_pay"], "statuses": ["open"]}, "limit": 1})).json()["items"][0]
    csv = f"account number,check number,amount,issue date,payee\n{acct['last4']},990001,1500.00,2026-10-01,File Vendor\n{acct['last4']},990002,abc,2026-10-01,Bad\n{acct['last4']},,5,2026-10-01,NoNumber\n"
    r = await app_client.post("/files/upload", headers=h, data={"kind": "positive_pay"}, files={"file": ("issues.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "partially_rejected" and r.json()["rows_ok"] == 1 and len(r.json()["errors_json"]) == 2
    assert (await app_client.post("/files/upload", headers=h, data={"kind": "weird"}, files={"file": ("x.csv", "a", "text/csv")})).status_code == 422
    assert (await app_client.post("/files/upload", headers=h, data={"kind": "positive_pay"}, files={"file": ("x.csv", "", "text/csv")})).status_code == 422
    # payments csv through the payment-import validator
    pay_csv = "rail,amount,payee,account\nach_credit,abc,Nobody,000\n"
    r = await app_client.post("/files/upload", headers=h, data={"kind": "payments", "debit_account_id": acct["id"]}, files={"file": ("pay.csv", pay_csv, "text/csv")})
    assert r.status_code == 200 and r.json()["status"] in ("rejected", "partially_rejected", "validated")
    # outbound generation
    g = await app_client.post("/files/generate", headers=h, json={"kind": "camt053", "date_from": "2026-09-01", "date_to": "2026-09-30"})
    assert g.status_code == 200 and g.json()["has_file"] and g.json()["status"] == "processed", g.text
    dl = await app_client.get(f"/files/{g.json()['id']}/download", headers=h)
    assert dl.status_code == 200 and b"camt.053" in dl.content
    assert (await app_client.post("/files/generate", headers=h, json={"kind": "pain002"})).status_code == 200
    assert (await app_client.post("/files/generate", headers=h, json={"kind": "nope"})).status_code == 422
    assert (await app_client.get("/files?direction=out&kind=camt053", headers=h)).json()["items"]
    viewer = await login(app_client, "northwind", "viewer1")
    assert (await app_client.post("/files/upload", headers=viewer, data={"kind": "positive_pay"}, files={"file": ("x.csv", "a,b", "text/csv")})).status_code == 403


async def test_daily_feed_and_erp_connectors(app_client, h):
    from app.core.db import write_session
    from app.domain.integrations.router import daily_feed

    async with write_session() as s:
        n = await daily_feed(s)
    assert n >= 1
    apps = (await app_client.get("/connected-apps", headers=h)).json()["items"]
    assert {a["app"] for a in apps} == {"sap", "oracle", "netsuite", "quickbooks", "xero"}
    assert (await app_client.post("/connected-apps/xero/sync", headers=h)).status_code == 409
    assert (await app_client.post("/connected-apps/xero/connect", headers=h)).json()["status"] == "connected"
    for name in ("xero", "quickbooks", "oracle"):
        await app_client.post(f"/connected-apps/{name}/connect", headers=h)
        r = await app_client.post(f"/connected-apps/{name}/sync", headers=h)
        assert r.status_code == 200 and r.json()["file"]["has_file"], (name, r.text)
    assert (await app_client.post("/connected-apps/nope/connect", headers=h)).status_code == 404


async def test_open_api_oauth_scopes_rate_limit_and_flow(app_client, h):
    from app.core.db import write_session
    from app.models.platform import ApiClient
    from sqlalchemy import select

    async def token(scope=""):
        r = await app_client.post("/open/oauth/token", data={"grant_type": "client_credentials", "client_id": "demo-client-erp", "client_secret": "demo-secret-erp", "scope": scope})
        return r

    tok = await token("balances.read payments.read")
    assert tok.status_code == 200, tok.text
    bearer = {"authorization": "Bearer " + tok.json()["access_token"]}
    assert (await app_client.post("/open/oauth/token", data={"grant_type": "client_credentials", "client_id": "demo-client-erp", "client_secret": "wrong"})).status_code == 401
    assert (await token("admin.everything")).status_code == 422
    bal = await app_client.get("/open/balances", headers=bearer)
    assert bal.status_code == 200 and bal.json()["items"], bal.text
    assert (await app_client.post("/open/payments", headers=bearer, json={"rail": "book", "payment_type": "x", "payment_subtype": "y", "debit_account_id": "a", "amount": "1"})).status_code == 403
    assert (await app_client.get("/open/balances", headers=h)).status_code == 401  # a user token is not a client token
    full = {"authorization": "Bearer " + (await token()).json()["access_token"]}
    exc = await app_client.get("/open/positive-pay/exceptions", headers=full)
    assert exc.status_code == 200 and "items" in exc.json()
    assert (await app_client.post("/open/transactions/search", headers=full, json={"limit": 3})).json()["items"]
    acct = (await app_client.get("/open/balances", headers=full)).json()["items"][0]["account_id"]
    p = await app_client.post("/open/payments", headers=full, json={"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": acct, "amount": "10.00", "submit": False})
    assert p.status_code in (200, 422), p.text
    # rate limit and revoke
    async with write_session() as s:
        c = await s.scalar(select(ApiClient).where(ApiClient.client_id == "demo-client-erp"))
        c.rate_limit_per_min = 5
    codes = [(await app_client.get("/open/balances", headers=full)).status_code for _ in range(8)]
    assert 429 in codes
    async with write_session() as s:
        c = await s.scalar(select(ApiClient).where(ApiClient.client_id == "demo-client-erp"))
        c.status = "revoked"
    assert (await app_client.get("/open/balances", headers=full)).status_code in (401, 429)
    assert (await token()).status_code == 401
