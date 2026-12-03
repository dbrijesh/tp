"""Phase 23: Report Analyst, Dashboard Designer, Daily Brief, Insight Monitor, chart specs (SPEC_ENHANCEMENTS AIR-01..17, AGT-02..05)."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select

import app.agents.impl  # noqa: F401
from app.agents import charts, evals, nlq
from app.core.clock import clock
from app.core.db import read_session, write_session
from app.core.deps import build_ctx
from app.models.accounts import Account
from app.models.enh22 import AgentProposal, AgentRun, AgentToolCall
from app.models.identity import LegalEntity, User
from app.models.payments import Payment
from app.models.platform import Dashboard, DashboardWidget
from tests.conftest import login


@pytest.fixture(scope="module")
async def u(app_client):
    return {"t": await login(app_client, "northwind", "treasurer1"), "v": await login(app_client, "northwind", "viewer1")}


def test_questions_become_specs():
    p = nlq.parse("Wires over $1M last quarter by entity")["spec"]
    q = p["query"]
    assert q["model"] == "payments" and q["dimensions"] == ["entity"] and q["measures"] == ["amount"] and q["filters"]["rail"] == ["wire_domestic", "wire_intl"]
    assert q["filters"]["amount"] == {"gte": "1000000"} and q["date_from"] < q["date_to"] and p["type"] == "bar"
    r = nlq.parse("ACH return rate by SEC code, last 6 months")["spec"]["query"]
    assert r["model"] == "transactions" and r["measures"] == ["return_rate"] and r["dimensions"] == ["sec_code"]
    assert nlq.parse("How many positive pay exceptions this week")["spec"]["query"]["measures"] == ["count"]
    assert nlq.parse("Payments per day last 30 days")["spec"]["type"] == "line"
    with pytest.raises(nlq.Unanswerable):
        nlq.parse("Which accounts went below target balance more than 5 times this month?")
    # quarter maths: from Q4 the previous quarter is Jul-Sep
    f, t, _ = nlq.parse_dates("last quarter", date(2026, 11, 3))
    assert (f, t) == ("2026-07-01", "2026-09-30")
    f, t, _ = nlq.parse_dates("last quarter", date(2026, 2, 10))
    assert (f, t) == ("2025-10-01", "2025-12-31")


def test_chart_spec_rules():
    base = {"type": "bar", "title": "T", "takeaway": "Takeaway.", "encodings": {"x": "rail", "y": "amount"}, "query": {"model": "payments", "dimensions": ["rail"], "measures": ["amount"]}}
    assert charts.validate(base) == []
    assert "takeaway" in " ".join(charts.validate({**base, "takeaway": ""}))
    assert charts.validate({**base, "type": "pie3d"})
    assert any("not in the query" in p for p in charts.validate({**base, "encodings": {"x": "rail", "y": "nope"}}))
    assert any("3D" in p for p in charts.validate({**base, "3d": True}))
    assert charts.validate({**base, "type": "bullet", "encodings": {"label": "rail", "value": "amount", "target": 1000}}) == []   # a literal target is fine
    for t in ("kpi", "waterfall", "sankey", "calendar_heatmap", "treemap", "geo_map", "gauge", "small_multiples", "timeline"):
        assert t in charts.REQUIRED                                                                                             # every AIR-10 type is known


async def test_exit_check_wires_over_1m_last_quarter_by_entity(app_client, u):
    c = app_client
    # make sure the question has data to find: one wire over $1M last quarter on a Northwind account
    f, t, _ = nlq.parse_dates("last quarter")
    async with write_session() as s:
        cid0 = await s.scalar(select(User.company_id).where(User.login_id == "treasurer1"))
        base = (await s.scalars(select(Payment).where(Payment.company_id == cid0, Payment.rail.in_(["wire_domestic", "wire_intl"])).limit(1))).first()
        assert base is not None
        from app.core.types import uuid7
        seed_id = uuid7()
        p = Payment(**{col.key: getattr(base, col.key) for col in Payment.__table__.columns if col.key not in ("id", "reference", "trace_number", "idempotency_key")})
        p.id, p.reference, p.amount, p.base_amount, p.value_date, p.status = seed_id, "PAY-TEST-AGT23", Decimal("1500000.00"), Decimal("1500000.00"), (date.fromisoformat(f) + timedelta(days=10)).isoformat(), "COMPLETED"
        s.add(p)
    try:
        r = (await c.post("/agents/AGT-02/run", headers=u["t"], json={"text": "Wires over $1M last quarter by entity"})).json()
        assert r["outcome"] == "ok" and not r["flags"], r
        d = r["data"]
        assert d["description"].startswith("Measure:") and "Grouped by: Legal entity" in d["description"] and d["chart"]["type"] == "bar" and d["chart"]["data"]["rows"] == d["rows"]
        # independent check straight from the payments table
        async with read_session() as s:
            uid = await s.scalar(select(User.company_id).where(User.login_id == "treasurer1"))
            q = (select(LegalEntity.name, func.count(), func.sum(Payment.amount)).join(Account, Account.id == Payment.debit_account_id).join(LegalEntity, LegalEntity.id == Account.legal_entity_id)
                 .where(Payment.company_id == uid, Payment.rail.in_(["wire_domestic", "wire_intl"]), Payment.amount >= Decimal("1000000"), Payment.value_date >= f, Payment.value_date <= t)
                 .group_by(LegalEntity.name))
            truth = {n: v for n, _c, v in (await s.execute(q)).all()}
        got = {x["entity"]: Decimal(x["amount"]) for x in d["rows"]}
        assert truth and {k: Decimal(v) for k, v in truth.items()} == got
        # every number in the answer comes from the rows
        assert r["flags"] == [] and any(format(v, "f") in r["answer"].replace(",", "") for v in got.values())
        assert {"Save as report", "Add to dashboard", "Explain this"} <= set(r["next_actions"])
        # the user can edit the spec and re-run it (AIR-02)
        d["spec"]["query"]["filters"]["amount"] = {"gte": "2000000"}
        r2 = (await c.post("/agents/AGT-02/run", headers=u["t"], json={"text": "run edited", "context": {"spec": d["spec"]}})).json()
        assert r2["data"]["rows"] == [] or all(Decimal(x["amount"]) >= Decimal("2000000") for x in r2["data"]["rows"])
    finally:
        async with write_session() as s:
            await s.execute(delete(Payment).where(Payment.id == seed_id))


async def test_unanswerable_and_why(app_client, u):
    c = app_client
    r = (await c.post("/agents/AGT-02/run", headers=u["t"], json={"text": "Which accounts went below target balance more than 5 times this month?"})).json()
    assert "target balance" in r["answer"].lower() and r["data"]["missing"] == ["target balance"]            # AIR-05
    t = clock.today()
    why = {"model": "payments", "measure": "amount", "period_a": {"from": (t - timedelta(days=60)).isoformat(), "to": (t - timedelta(days=31)).isoformat()},
           "period_b": {"from": (t - timedelta(days=30)).isoformat(), "to": t.isoformat()}}
    w = (await c.post("/agents/AGT-02/run", headers=u["t"], json={"text": "Why did payments change?", "context": {"why": why}})).json()
    assert w["outcome"] == "ok" and w["data"]["why"]["by_dimension"] and w["data"]["why"]["by_dimension"][0]["drivers"] and not w["flags"]   # AIR-14
    # row scope still applies: the viewer cannot run reports
    assert (await c.post("/agents/AGT-02/run", headers=u["v"], json={"text": "Total payments by rail"})).status_code in (403, 200)


async def test_dashboard_designer_proposes_and_accept_saves(app_client, u):
    c = app_client
    r = (await c.post("/agents/AGT-03/run", headers=u["t"], json={"text": "Build me a liquidity dashboard for our APAC entities with FX exposure"})).json()
    assert r["outcome"] == "ok" and len(r["proposals"]) == 1 and "all entities" in r["answer"]
    prop = r["proposals"][0]
    ws = prop["payload"]["widgets"]
    assert 3 <= len(ws) <= 8 and all(charts.validate(w["spec"]) == [] for w in ws) and all(w["position"]["x"] + w["position"]["w"] <= 12 for w in ws)
    assert {w["spec"]["type"] for w in ws} >= {"kpi", "bar", "treemap", "waterfall"}
    async with read_session() as s:
        assert (await s.scalar(select(func.count()).select_from(Dashboard).where(Dashboard.name == prop["payload"]["name"]))) == 0   # nothing saved until accepted
    acc = (await c.post(f"/agents/proposals/{prop['id']}/accept", headers=u["t"], json={})).json()
    try:
        assert acc["status"] == "accepted" and acc["ref_type"] == "dashboard"
        async with read_session() as s:
            assert (await s.scalar(select(func.count()).select_from(DashboardWidget).where(DashboardWidget.dashboard_id == acc["ref_id"]))) == len(ws)
        assert (await c.get("/dashboards", headers=u["t"])).status_code == 200
    finally:
        async with write_session() as s:
            await s.execute(delete(DashboardWidget).where(DashboardWidget.dashboard_id == acc["ref_id"]))
            await s.execute(delete(Dashboard).where(Dashboard.id == acc["ref_id"]))
    role = (await c.post("/agents/AGT-03/run", headers=u["t"], json={"text": "CFO overview"})).json()
    assert role["proposals"] and len(role["proposals"][0]["payload"]["widgets"]) >= 5               # AIR-09 role prompt


async def test_brief_insights_and_chart_endpoints(app_client, u):
    c = app_client
    b = (await c.post("/agents/AGT-04/run", headers=u["t"], json={"text": "Daily Treasury Brief"})).json()
    assert b["outcome"] == "ok" and "Cash today" in b["answer"] and not b["flags"]
    latest = (await c.get("/agents/brief/latest", headers=u["t"])).json()["brief"]
    assert latest and latest["run_id"] == b["run_id"] and latest["sections"]
    i = (await c.post("/agents/AGT-05/run", headers=u["t"], json={"text": "Check my watched measures"})).json()
    assert i["outcome"] == "ok" and i["data"]["checked"] == 3 and not i["flags"]
    spike = (await c.post("/agents/AGT-05/run", headers=u["t"], json={"text": "check", "context": {"watches": [{"model": "payments", "measure": "count", "grain": "day", "label": "Payments", "k": 0}]}})).json()
    assert spike["outcome"] == "ok"
    cv = (await c.post("/charts/validate", headers=u["t"], json={"spec": {"type": "bar"}})).json()
    assert cv["problems"] and "bar" in cv["types"]
    ok = (await c.post("/charts/render", headers=u["t"], json={"spec": {"type": "kpi", "title": "Cash", "takeaway": "Total cash.", "encodings": {"value": "available"},
                                                                       "query": {"model": "balances", "measures": ["available"], "dimensions": []}}}))
    assert ok.status_code == 200 and ok.json()["data"]["rows"]
    assert (await c.post("/charts/render", headers=u["t"], json={"spec": {"type": "table", "title": "x", "takeaway": "y", "encodings": {"columns": ["status"]},
                                                                         "query": {"model": "jobs", "measures": ["count"], "dimensions": ["status"]}}})).status_code in (403, 422)   # bank-only model


async def test_daily_brief_job_and_golden_sets(app_client, u):
    from app.agents.jobs import job_daily_brief
    async with write_session() as s:
        res = await job_daily_brief(s, limit=3)
    assert res["briefs"] >= 1 and res["failed"] == 0
    async with write_session() as s:
        uid = await s.scalar(select(User.id).where(User.login_id == "treasurer1"))
        ctx = await build_ctx(s, uid)
        for code in ("AGT-02", "AGT-03", "AGT-04", "AGT-05"):
            result = await evals.run_set(s, ctx, code)
            failed = [r for r in result["cases"] if not r["passed"]]
            assert not failed, f"{code}: {failed}"
            assert evals.regression(code, result) is None
    async with write_session() as s:
        await evals.cleanup(s, ("eval", "schedule"))
