"""Phase 31: product and pricing studio (SPEC_BANK_ADMIN 6.1). Fee maths, versioned price lists, lifecycle, usage counters and plan changes."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.models.identity import Company
from app.models.pricing31 import CompanyPlan, PlanChange, UsageCounter
from app.pricing import service as pr
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _cid(code="northwind"):
    async with read_session() as s:
        return await s.scalar(select(Company.id).where(Company.short_code == code))


async def _reset(cid: str):
    async with write_session() as s:
        await s.execute(delete(PlanChange).where(PlanChange.company_id == cid))
        await s.execute(delete(CompanyPlan).where(CompanyPlan.company_id == cid))


def test_fee_models_use_exact_decimal_maths():
    per = {"metric": "payments_wire", "model": "per_unit", "rate": "14.00", "included": 10}
    assert pr.fee_for(per, 4)[0] == 0 and pr.fee_for(per, 15)[0] == Decimal("70.00")
    tiered = {"metric": "payments_ach", "model": "tiered", "included": 100, "bands": [{"up_to": 500, "rate": "0.25"}, {"up_to": 5000, "rate": "0.18"}, {"up_to": None, "rate": "0.12"}]}
    assert pr.fee_for(tiered, 100)[0] == 0
    assert pr.fee_for(tiered, 700)[0] == Decimal("143.00")  # 600 units: 500 at 0.25, 100 at 0.18
    assert pr.fee_for(tiered, 1100)[0] == Decimal("125.00") + Decimal("0.18") * 500
    vol = {"metric": "payments_ach", "model": "volume", "included": 0, "bands": [{"up_to": 2000, "rate": "0.10"}, {"up_to": None, "rate": "0.05"}]}
    assert pr.fee_for(vol, 1000)[0] == Decimal("100.00") and pr.fee_for(vol, 3000)[0] == Decimal("150.00")  # the whole volume gets the band's rate
    bill = pr.price(pr.seed_plans()["essentials"], {"payments_ach": 150, "active_users": 7})
    assert bill["total"] == "209.00" and bill["lines"][0]["amount"] == "150.00"  # 150 + (150-50) x 0.35 + (7-5) x 12


def test_price_lists_are_checked_before_they_are_saved():
    from app.core.errors import AppError

    ok = dict(pr.seed_plans()["growth"])
    pr.validate_plan(dict(ok))
    for bad in ({**ok, "key": "Bad Key"}, {**ok, "monthly_fee": "-1"}, {**ok, "products": ["ACHO"]}, {**ok, "products": ["ZZZ"]},
                {**ok, "fees": [{"metric": "payments_ach", "model": "per_unit", "rate": "x"}]}, {**ok, "fees": [{"metric": "nope", "model": "per_unit", "rate": "1"}]},
                {**ok, "fees": [{"metric": "payments_ach", "model": "tiered", "bands": [{"up_to": 10, "rate": "1"}]}]},
                {**ok, "fees": [{"metric": "payments_ach", "model": "tiered", "bands": [{"up_to": 10, "rate": "1"}, {"up_to": 5, "rate": "1"}, {"up_to": None, "rate": "1"}]}]},
                {**ok, "fees": [{"metric": "payments_ach", "model": "per_unit", "rate": "1"}, {"metric": "payments_ach", "model": "per_unit", "rate": "2"}]}):
        with pytest.raises(AppError):
            pr.validate_plan(dict(bad))


async def test_usage_is_rebuilt_from_source_rows_and_a_rerun_gives_the_same_numbers(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    from app.core.types import utcnow

    p = utcnow().strftime("%Y-%m")
    a = (await app_client.post(f"/sam/pricing/usage/rebuild?period={p}", headers=mk)).json()
    b = (await app_client.post(f"/sam/pricing/usage/rebuild?period={p}", headers=mk)).json()
    assert a == b and a["counters"] >= 1
    first = (await app_client.get(f"/sam/pricing/usage?period={p}", headers=mk)).json()
    await app_client.post(f"/sam/pricing/usage/rebuild?period={p}", headers=mk)
    assert (await app_client.get(f"/sam/pricing/usage?period={p}", headers=mk)).json() == first
    assert any(i["metric"] == "active_users" and i["qty"] > 0 for i in first["items"])
    assert (await app_client.post("/sam/pricing/usage/rebuild?period=2026-13", headers=mk)).status_code == 422
    cid = await _cid()
    st = (await app_client.get(f"/sam/pricing/companies/{cid}/statement?period={p}", headers=mk)).json()
    assert st["plan"] == "growth" and st["lines"][0]["item"] == "Monthly fee" and Decimal(st["total"]) >= Decimal("600.00")


async def test_a_price_list_goes_through_maker_checker_and_simulation_shows_the_revenue_effect(app_client):
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    from app.core.types import utcnow

    p = utcnow().strftime("%Y-%m")
    await app_client.post(f"/sam/pricing/usage/rebuild?period={p}", headers=mk)
    plan = dict(pr.seed_plans()["growth"])
    plan["fees"] = [{**f, "rate": "0.00"} if f["metric"] == "active_users" else f for f in plan["fees"]]
    sim = (await app_client.post("/sam/pricing/simulate", headers=mk, json={"plan": plan, "period": p})).json()
    assert sim["companies"] >= 1 and Decimal(sim["change_total"]) <= 0 and Decimal(sim["proposed_total"]) <= Decimal(sim["now_total"])
    prop = (await app_client.post("/sam/pricing/plans", headers=mk, json={"plan": {**plan, "key": "growth_test", "name": "Growth test"}, "comment": "Test"})).json()
    assert prop["state"] == "draft"
    base = f"/sam/pricing/plans/growth_test/{prop['version']}"
    assert (await app_client.post(base + "/submit", headers=mk)).json()["state"] == "in_review"
    assert (await app_client.post(base + "/approve", headers=mk, json={})).status_code == 403
    assert (await app_client.post(base + "/approve", headers=ck, json={})).json()["state"] == "approved"
    assert (await app_client.post(base + "/activate", headers=ck)).json()["state"] == "active"
    items = {i["key"]: i for i in (await app_client.get("/sam/pricing/plans", headers=mk)).json()["items"]}
    assert items["growth_test"]["seed"] is False and items["growth_test"]["versions"][0]["state"] == "active"
    # a bad list is refused with a plain message
    bad = await app_client.post("/sam/pricing/plans", headers=mk, json={"plan": {**plan, "products": ["ACHO"]}})
    assert bad.status_code == 422 and "needs" in bad.text


async def test_product_lifecycle_follows_the_allowed_steps_and_blocks_retiring_a_product_in_use(app_client):
    mk, ck = await login(app_client, None, "platform1", staff=True), await login(app_client, None, "platform2", staff=True)
    items = {i["code"]: i for i in (await app_client.get("/sam/pricing/lifecycle", headers=mk)).json()["items"]}
    assert items["CARD"]["state"] == "pilot" and "active" in items["CARD"]["next"]
    jump = await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": "CARD", "state": "retired"})
    assert jump.status_code == 400 and "can go to" in jump.text
    assert (await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": "NOPE", "state": "active"})).status_code == 404
    assert (await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": "CARD", "state": "weird"})).status_code == 422
    async with read_session() as s:
        from app.models.sam import ProductEnrollment

        used = await s.scalar(select(ProductEnrollment.product_code).where(ProductEnrollment.status == "active").limit(1))
    assert used, "the demo data enrols companies in products"
    r = (await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": used, "state": "sunset", "note": "Test"})).json()
    base = f"/sam/pricing/lifecycle/{used}/{r['version']}"
    await app_client.post(base + "/submit", headers=mk)
    await app_client.post(base + "/approve", headers=ck, json={})
    await app_client.post(base + "/activate", headers=ck)
    after = {i["code"]: i for i in (await app_client.get("/sam/pricing/lifecycle", headers=mk)).json()["items"]}
    assert after[used]["state"] == "sunset"
    retire = await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": used, "state": "retired"})
    assert retire.status_code == 422 and "Move them off" in retire.text
    back = (await app_client.post("/sam/pricing/lifecycle", headers=mk, json={"code": used, "state": "active", "note": "Test cleanup"})).json()  # sunset can return to active
    b2 = f"/sam/pricing/lifecycle/{used}/{back['version']}"
    await app_client.post(b2 + "/submit", headers=mk)
    await app_client.post(b2 + "/approve", headers=ck, json={})
    await app_client.post(b2 + "/activate", headers=ck)
    again = {i["code"]: i for i in (await app_client.get("/sam/pricing/lifecycle", headers=mk)).json()["items"]}
    assert again[used]["state"] == "active"


async def test_upgrade_starts_now_with_proration_and_downgrade_waits_for_next_month(app_client):
    cid = await _cid()
    h = await login(app_client, "northwind", "admin1")
    try:
        cmp_ = (await app_client.get("/pricing/plans", headers=h)).json()
        assert cmp_["current"] == "growth" and [p["key"] for p in cmp_["plans"] if p["key"] in pr.seed_plans()] == ["essentials", "growth", "premium"]
        up = (await app_client.post("/pricing/my-plan/change", headers=h, json={"plan": "premium"})).json()
        assert up["status"] == "applied" and Decimal(up["proration"]["net"]) > 0 and up["from"] == "growth"
        assert (await app_client.post("/pricing/my-plan/change", headers=h, json={"plan": "premium"})).status_code == 422
        mine = (await app_client.get("/pricing/my-plan", headers=h)).json()
        assert mine["plan"] == "premium" and mine["history"][0]["to"] == "premium"
        down = (await app_client.post("/pricing/my-plan/change", headers=h, json={"plan": "essentials"})).json()
        assert down["status"] == "scheduled" and "ACHO" in down["products_lost"] and down["effective_date"].endswith("-01")
        assert (await app_client.post("/pricing/my-plan/change", headers=h, json={"plan": "growth"})).status_code == 400  # one change at a time
        assert (await app_client.get("/pricing/my-plan", headers=h)).json()["scheduled"]["to"] == "essentials"
        assert (await app_client.post("/pricing/my-plan/cancel", headers=h)).json()["status"] == "cancelled"
        assert (await app_client.post("/pricing/my-plan/cancel", headers=h)).status_code == 404
        await app_client.post("/pricing/my-plan/change", headers=h, json={"plan": "essentials"})
        async with write_session() as s:  # the first of next month arrives
            assert await pr.apply_due(s, date(2099, 1, 1)) >= 1
        assert (await app_client.get("/pricing/my-plan", headers=h)).json()["plan"] == "essentials"
    finally:
        await _reset(cid)


def test_proration_is_by_days_left_in_the_month():
    seed = pr.seed_plans()
    r = pr.proration(seed["growth"], seed["premium"], date(2026, 12, 16))
    assert r["days_in_month"] == 31 and r["days_left"] == 16
    assert r["net"] == "619.35" and r["credit"] == "309.68" and r["charge"] == "929.03"


async def test_only_company_admins_change_plans_and_only_pricing_staff_edit_price_lists(app_client):
    v = await login(app_client, "northwind", "viewer1")
    assert (await app_client.post("/pricing/my-plan/change", headers=v, json={"plan": "premium"})).status_code == 403
    assert (await app_client.get("/pricing/my-plan", headers=v)).status_code == 403
    aud = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.get("/sam/pricing/plans", headers=aud)).status_code == 200
    assert (await app_client.post("/sam/pricing/plans", headers=aud, json={"plan": dict(pr.seed_plans()["growth"])})).status_code == 403
    assert (await app_client.post("/sam/pricing/usage/rebuild", headers=aud)).status_code == 403
    assert (await app_client.get("/sam/pricing/plans")).status_code in (401, 403)


async def test_the_usage_job_runs():
    from app.bankadmin.jobs import HANDLERS

    async with write_session() as s:
        out = await HANDLERS["BJ-41"](s)
    assert out["counters"] >= 1 and "plan_changes_applied" in out
    async with read_session() as s:
        assert (await s.scalars(select(UsageCounter).limit(1))).first() is not None
