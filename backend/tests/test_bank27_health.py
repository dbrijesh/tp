"""Phase 27: client health score, portfolio and next best product (SPEC_BANK_ADMIN 3.2)."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.db import read_session, write_session
from app.health import service as hs
from app.models.entitlements import CompanyService
from app.models.identity import Company
from app.models.onboarding import ClientHealth, NbpSuggestion
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def A(app_client):
    return await login(app_client, None, "platform1", staff=True)


def test_parts_are_bounded_carry_reasons_and_move_the_right_way():
    base = {"users": 10, "active_users_30d": 9, "active_user_change_pct": 0.0, "logins_30d": 90, "payments_30d": 300, "volume_change_pct": 5.0, "rails_used_90d": ["ach_credit", "wire_domestic", "check"],
            "services_enrolled": 12, "enrolled": [], "products_used": 3, "fraud_cases_90d": 0, "open_service_requests": 0, "risky_admin_changes_30d": 0, "hardware_tokens": 0}
    good = hs.parts_from(base)
    bad = hs.parts_from({**base, "active_users_30d": 2, "active_user_change_pct": -60.0, "logins_30d": 4, "volume_change_pct": -45.0, "fraud_cases_90d": 2, "open_service_requests": 4, "products_used": 1})
    for p in (good, bad):
        assert all(0 <= p[k] <= 100 for k in ("adoption", "usage", "fraud_risk", "attrition_risk", "overall"))
        assert all(p["reasons"][k] for k in p["reasons"])
    assert good["overall"] > bad["overall"] and good["band"] == "healthy" and bad["band"] in ("watch", "at_risk")
    assert bad["fraud_risk"] > good["fraud_risk"] and bad["attrition_risk"] > good["attrition_risk"]
    assert any("fell" in r for r in bad["reasons"]["adoption"]) and any("fraud" in r.lower() for r in bad["reasons"]["fraud_risk"])


async def test_company_health_endpoint_and_stored_history(app_client, A):
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.status == "active").limit(1))
    r = await app_client.get(f"/sam/health/companies/{cid}", headers=A)
    assert r.status_code == 200, r.text
    d = r.json()
    assert set(d) >= {"adoption", "usage", "fraud_risk", "attrition_risk", "overall", "band", "reasons", "facts", "history", "suggestions"}
    assert (await app_client.post("/sam/health/refresh", headers=A, json={"company_id": cid})).json()["companies"] == 1
    async with read_session() as s:
        rows = (await s.scalars(select(ClientHealth).where(ClientHealth.company_id == cid))).all()
    assert len(rows) == 1 and rows[0].reasons_json["attrition_risk"]
    await app_client.post("/sam/health/refresh", headers=A, json={"company_id": cid})  # a second run the same day updates the row
    async with read_session() as s:
        assert len((await s.scalars(select(ClientHealth).where(ClientHealth.company_id == cid))).all()) == 1


async def test_portfolio_lists_companies_with_a_band(app_client, A):
    r = await app_client.get("/sam/health/portfolio", headers=A)
    assert r.status_code == 200 and len(r.json()["items"]) >= 2
    assert all(i["band"] in ("healthy", "watch", "at_risk") for i in r.json()["items"])


async def test_next_best_product_needs_all_three_conditions(app_client, A):
    """Not enrolled, used by at least 40% of same-segment peers, and a need seen in the company's own payments."""
    async with read_session() as s:
        peers_by_seg: dict[str, list[str]] = {}
        for c in (await s.scalars(select(Company).where(Company.status == "active"))).all():
            peers_by_seg.setdefault(c.segment, []).append(c.id)
        seg, ids = next((k, v) for k, v in peers_by_seg.items() if len(v) >= 4)
        subject = ids[0]
    async with write_session() as s:  # peers all use lockbox; the subject does not, and has no check receipts, so no suggestion
        for cid in ids[1:]:
            row = await s.scalar(select(CompanyService).where(CompanyService.company_id == cid, CompanyService.service_code == "lockbox"))
            if row:
                row.enabled = True
            else:
                s.add(CompanyService(company_id=cid, service_code="lockbox", enabled=True))
        mine = await s.scalar(select(CompanyService).where(CompanyService.company_id == subject, CompanyService.service_code == "lockbox"))
        if mine:
            mine.enabled = False
    hs.NEED_THRESHOLD["manual_checks_in"] = 10**9  # no company has this much, so the need is not observed
    async with read_session() as s:
        got = await hs.suggest(s, subject)
        assert all(x["product_code"] != "lockbox" for x in got)  # peers use it, but no observed need
        assert len(got) <= 3 and all(x["reason"] and x["peer_share"] >= 0.4 for x in got)
    hs.NEED_THRESHOLD["manual_checks_in"] = 0  # now any activity counts as the need
    try:
        async with read_session() as s:
            got = await hs.suggest(s, subject)
        assert any(x["product_code"] == "lockbox" for x in got)
        lock = next(x for x in got if x["product_code"] == "lockbox")
        assert lock["peer_share"] >= 0.4 and "90 days" in lock["reason"]
        async with write_session() as s:
            await hs.refresh_suggestions(s, subject)
        r = await app_client.get(f"/sam/health/companies/{subject}", headers=A)
        sid = next(x["id"] for x in r.json()["suggestions"] if x["product_code"] == "lockbox")
        bad = await app_client.post(f"/sam/health/suggestions/{sid}", headers=A, json={"status": "dismissed"})
        assert bad.status_code == 422
        ok = await app_client.post(f"/sam/health/suggestions/{sid}", headers=A, json={"status": "dismissed", "outcome": "Client does not receive checks"})
        assert ok.status_code == 200
        async with write_session() as s:  # a dismissed suggestion is not reopened by the next refresh
            await hs.refresh_suggestions(s, subject)
        async with read_session() as s:
            assert (await s.scalar(select(NbpSuggestion.status).where(NbpSuggestion.id == sid))) == "dismissed"
    finally:
        hs.NEED_THRESHOLD["manual_checks_in"] = 5
        async with write_session() as s:
            for cid in ids[1:]:
                row = await s.scalar(select(CompanyService).where(CompanyService.company_id == cid, CompanyService.service_code == "lockbox"))
                if row:
                    row.enabled = False


async def test_health_needs_permission(app_client):
    assert (await app_client.get("/sam/health/portfolio")).status_code in (401, 403)
