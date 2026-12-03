"""Every R-SAM report added by the bank admin spec runs in both variants and returns a header and columns. Each phase appends its report ids here."""
from __future__ import annotations

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio

NEW = ["R-SAM-46", "R-SAM-47", "R-SAM-48", "R-SAM-49", "R-SAM-50", "R-SAM-51", "R-SAM-52", "R-SAM-53", "R-SAM-55", "R-SAM-56", "R-SAM-57", "R-SAM-64", "R-SAM-65", "R-SAM-67", "R-SAM-68", "R-SAM-70", "R-SAM-71", "R-SAM-72", "R-SAM-73", "R-SAM-74", "R-SAM-58", "R-SAM-59", "R-SAM-60", "R-SAM-61", "R-SAM-62", "R-SAM-63", "R-SAM-66", "R-SAM-69"]


async def test_new_reports_run_in_both_variants(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    cat = {r["id"] for r in (await app_client.get("/sam/reports/catalog", headers=h)).json()["items"]}
    missing = [r for r in NEW if r not in cat]
    assert not missing, missing
    for rid in NEW:
        for v in ("summary", "detail"):
            r = await app_client.post(f"/sam/reports/{rid}/run", headers=h, json={"variant": v})
            assert r.status_code == 200, (rid, v, r.text[:300])
            body = r.json()
            res = body.get("result", body)
            assert res["columns"] and "rows" in res, (rid, v, list(res)[:8])


async def test_a_client_cannot_run_bank_reports(app_client):
    h = await login(app_client, "northwind", "admin1")
    assert (await app_client.post("/sam/reports/R-SAM-50/run", headers=h, json={})).status_code in (401, 403, 404)
