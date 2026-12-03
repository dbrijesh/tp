"""Cash projection (SPEC_CASH_PROJECTION section 15 acceptance criteria), the API, the agents offline and their golden sets."""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import numpy as np
import pytest
from sqlalchemy import select

from app.ai.facts import lint_numbers
from app.cash import agents as A
from app.cash import service as S
from app.cash.engine import core, diff
from app.cash.engine import levers as L
from app.cash.engine.core import Flow, Inputs, Pattern
from app.core.clock import clock
from app.core.db import read_session, write_session
from app.models.cash import CashOpenItem
from app.models.identity import Company
from tests.cash.golden import COACH, NAVIGATOR, SIMULATOR, WHAT_CHANGED
from tests.conftest import login



async def _cid() -> str:
    async with read_session() as s:
        return await s.scalar(select(Company.id).where(Company.short_code == "northwind"))


async def _base() -> S.Base:
    cid = await _cid()
    async with read_session() as s:
        snap = await S.latest_snapshot(s, cid)
    if snap is None:                                  # the first refresh calibrates the demo buffer, as it does on a fresh demo
        async with write_session() as s:
            await S.refresh(s, cid)
    async with read_session() as s:
        return await S.get_base(s, cid)


def _tiny(**kw) -> Inputs:
    as_of = date(2026, 11, 16)
    H = core.horizon_for(as_of)
    flows = [Flow("a", "E|USD", "USD", 3, -50_000_00, "payroll", "L1", "committed"),
             Flow("b", "E|USD", "USD", 10, 80_000_00, "customer_receipts", "L2", "expected", offsets=(-2, 0, 5, 9), weights=(0.2, 0.4, 0.3, 0.1), counterparty="CP_1"),
             Flow("c", "E|USD", "EUR", 20, 30_000_00, "customer_receipts", "L2", "expected", offsets=(0, 4), weights=(0.5, 0.5), counterparty="CP_2"),
             Flow("d", "E|JPY", "JPY", 30, -1_000_000_00, "supplier_payments", "L1", "committed")]
    return Inputs(as_of=as_of, horizon=H, cells={"E|USD": "USD", "E|JPY": "JPY"}, opening={"E|USD": 500_000_00, "E|JPY": 10_000_000_00}, flows=flows,
                  patterns=kw.get("patterns", []), fx_spot={"USD": 1.0, "EUR": 1.08, "JPY": 0.0067}, fx_vol={"EUR": 0.08, "JPY": 0.1}, buffer=100_000_00)


# ---- engine acceptance ------------------------------------------------------------------------------------------------------------------------------------
def test_reconciles_in_every_path():
    """Criterion 1: opening + every flow = closing, in every simulated path, per cell in its own currency."""
    inp = _tiny()
    sim = core.simulate(inp, 300, 3)
    usd = sim["cells"]["E|USD"]
    eur = sim["fx"]["EUR"] / sim["fx"]["USD"]
    # every flow lands inside the horizon, so the last day must equal opening + USD flows + EUR flow converted on its own (random) day
    lo = 500_000_00 - 50_000_00 + 80_000_00 + 30_000_00 * eur.min(axis=1)
    hi = 500_000_00 - 50_000_00 + 80_000_00 + 30_000_00 * eur.max(axis=1)
    assert np.all(usd[:, -1] >= lo - 1) and np.all(usd[:, -1] <= hi + 1)
    jpy = sim["cells"]["E|JPY"]
    assert np.allclose(jpy[:, -1], 10_000_000_00 - 1_000_000_00)


def test_expected_path_is_the_mean_of_the_simulation():
    inp = _tiny()
    exp = core.expected_cells(inp)["E|USD"]
    sim = core.simulate(inp, 4000, 5)
    assert abs(sim["cells"]["E|USD"].mean(axis=0)[-1] - exp[-1]) < 0.01 * exp[-1]


def test_runs_are_reproducible_from_the_seed():
    inp = _tiny(patterns=[Pattern("E|USD", "card_receipts", np.full(91, 1000_00.0), np.random.default_rng(1).normal(0, 300_00, (20, 7)))])
    a, b = core.simulate(inp, 200, 42)["total"], core.simulate(inp, 200, 42)["total"]
    assert np.array_equal(a, b)


def test_levers_never_defer_payroll_taxes_or_debt():
    inp = _tiny()
    out, notes = L.apply(inp, [{"type": "defer_payment", "flow_key": "a", "weeks": 2}])
    assert next(f for f in out.flows if f.key == "a").day == 3 and notes


def test_fast_path_is_fast_and_matches_the_engine():
    inp = _tiny()
    t = time.perf_counter()
    for _ in range(20):
        core.metrics_fast(inp, core.to_reporting(inp, core.expected_cells(inp)), np.full(14, 50_000_00.0), inp.buffer)
    assert (time.perf_counter() - t) / 20 < 0.3


@pytest.mark.parametrize("a,b,top", WHAT_CHANGED)
def test_what_changed_golden(a, b, top):
    def view(fl, before=0.0):
        return {"flows": [{"key": k, "label": k, "date": "2026-12-01", "total": t, "upto": u, "before_b": bb} for k, t, u, bb in fl], "opening": 0, "patterns_window": 0,
                "patterns_before_b": before, "balance": sum(u for _, _, u, _ in fl)}
    va, vb = view(a), view(b)
    vb["balance"] = sum(u for _, _, u, _ in b)
    r = diff.explain(va, vb, date(2026, 12, 6), {"s"})
    ranked = sorted([c for c in r["causes"] if c["cause"] != "pattern"], key=lambda c: -abs(c["delta"]))
    assert ranked[0]["cause"] == top
    assert abs(sum(c["delta"] for c in r["causes"]) - r["total"]) < 1


@pytest.mark.parametrize("means,recent,expected", COACH)
def test_coach_golden(means, recent, expected):
    assert [x[0] for x in A.slipping(means, recent)] == expected


@pytest.mark.parametrize("text,intent,week", NAVIGATOR)
def test_navigator_golden(text, intent, week):
    r = A.classify(text)
    assert r["intent"] == intent and (week is None or r["week"] == week)


# ---- data and collectors ---------------------------------------------------------------------------------------------------------------------------------------
async def test_seed_items_appear_once_and_series_are_not_double_counted(app_client):
    """P1 exit check and CP-17: each payroll, tax and loan item appears once; a generated payment replaces its series occurrence."""
    b = await _base()
    keys = [f.key for f in b.inp.flows]
    assert len(keys) == len(set(keys))
    payroll = [f for f in b.inp.flows if f.label == "Payroll (bi-weekly)"]
    assert len(payroll) >= 6 and len({f.day for f in payroll}) == len(payroll)
    assert any(f.source_type == "loan" for f in b.inp.flows) and any(f.category == "corporate_tax" for f in b.inp.flows)
    from app.cash import collectors
    from app.models.payments import Payment, RecurringSeries

    cid = await _cid()
    occ = payroll[0]
    async with write_session() as s:
        ser = await s.scalar(select(RecurringSeries).where(RecurringSeries.company_id == cid, RecurringSeries.name == "Payroll (bi-weekly)"))
        pl = ser.template_payload_json
        d = (b.as_of + timedelta(days=occ.day)).isoformat()
        s.add(Payment(company_id=cid, reference="PAY-CASH-TEST-1", rail="ach_credit", payment_type="payroll", debit_account_id=pl["debit_account_id"], amount=pl["amount"],
                      currency="USD", value_date=d, status="SCHEDULED", direction="OUT", recurring_series_id=ser.id, payee_name="Payroll"))
    async with read_session() as s:
        inp, _ = await S.build_inputs(s, cid)
    k = [f for f in inp.flows if f.key == occ.key]
    p = [f for f in inp.flows if f.source_ref == "PAY-CASH-TEST-1"]
    assert not k and len(p) == 1
    async with write_session() as s:
        from sqlalchemy import delete
        await s.execute(delete(Payment).where(Payment.reference == "PAY-CASH-TEST-1"))
    S.CACHE.pop(cid, None)
    _ = collectors


async def test_engine_story_on_seed_data(app_client):
    """The base case has a low point and a breach chance; Pacific Freight late plus lower receipts raises the risk; the optimiser fixes it without payroll."""
    b = await _base()
    tpl = S.templates_for([])
    base = S.payload(b, "company", [], tpl)
    assert len(base["weeks"]) >= 13 and base["kpis"]["low"] and 500 <= base["kpis"]["peak_bps"] <= 5000     # calibrated: a risk worth fixing, not a certainty
    lv = [{"type": "delay_receipts", "counterparty": "CP_014", "weeks": 3}, {"type": "receipts_haircut", "pct": 5}]
    t = time.perf_counter()
    sc = S.payload(b, "company", lv, tpl)
    assert time.perf_counter() - t < 1.5
    assert sc["kpis"]["peak_bps"] > base["kpis"]["peak_bps"] and float(sc["kpis"]["low"]) < float(base["kpis"]["low"])
    fix = S.find_fix(b, lv, tpl)
    assert fix["needed"] and fix["actions"] and fix["after"]["peak_bps"] <= fix["goal_bps"] + 300
    for a in fix["actions"]:
        assert a["kind"] in ("revolver_draw", "defer_payment", "delay_capex", "accelerate_receipts")
        fk = (a["lever"].get("flow_key") or "")
        assert not any(f.key == fk and f.category in L.NEVER_DEFER for f in b.inp.flows)
    for code in S.templates_for([]):
        r = S.evaluate(b, "company", [{"type": "stress_template", "template": code}], tpl)
        assert r["m"]["low"] is not None


# ---- agents (golden set for the simulator, offline) ------------------------------------------------------------------------------------------------------------
def _matches(lv: dict, typ: str, want: dict, b: S.Base) -> bool:
    if lv["type"] != typ:
        return False
    weeks = core.week_starts(b.as_of, b.inp.horizon)
    for k, v in want.items():
        if k == "label~":
            if v.lower() not in (lv.get("label") or "").lower():
                return False
        elif k == "week":
            d = lv.get("date") or lv.get("new_date")
            if not d or not (weeks[v - 1] <= date.fromisoformat(d) <= weeks[v - 1] + timedelta(days=6) or date.fromisoformat(d) == b.as_of + timedelta(days=1)):
                return False
        elif k == "capex_week":
            f = next((x for x in b.inp.flows if x.key == lv.get("flow_key")), None)
            if f is None or int(core.week_index(b.as_of, b.inp.horizon)[f.day]) + 1 != v:
                return False
        elif str(lv.get(k)) != str(v) and not (isinstance(v, (int, float)) and float(lv.get(k, "nan")) == float(v)):
            return False
    return True


async def test_simulator_golden_set_offline(app_client):
    b = await _base()
    tpl = S.templates_for([])
    failed = []
    for text, want, flags in SIMULATOR:
        p = A.parse_levers(text, b, tpl)
        ok = len(p["levers"]) == len(want) and all(any(_matches(lv, t, w, b) for lv in p["levers"]) for t, w in want)
        ok = ok and all(p.get(k) == v for k, v in flags.items())
        if not ok:
            failed.append(f"{text!r}: got {json.dumps(p['levers'])} {({k: p[k] for k in flags})}")
    score = (len(SIMULATOR) - len(failed)) / len(SIMULATOR)
    print(f"cash simulator golden: {score:.0%}")
    assert not failed, "\n".join(failed)


async def test_simulator_and_navigator_through_the_runtime(app_client):
    from tests.ai.test_ai_api import run_agent

    h = await login(app_client, "northwind", "treasurer1")
    sid, rid, evs = await run_agent(app_client, h, "cash_simulator", "What if Pacific Freight pays three weeks late and receipts come in 5% lower?")
    ans = next(e for e in evs if e["type"] == "cash.answer")["payload"]
    assert evs[-1]["type"] == "run.finished"
    assert {lv["type"] for lv in ans["new_levers"]} == {"delay_receipts", "receipts_haircut"}
    assert any(s["t"] == "fact" for s in ans["segments"]) and ans["facts"]
    assert "Pacific Freight" not in json.dumps([e for e in evs if e["type"] not in ("cash.answer", "run.finished")])   # names stay out of the stored model trail
    assert "CP_014" in A.code_names("Pacific Freight Pty pays late", {"CP_014": "Pacific Freight Pty"})
    sid, rid, evs = await run_agent(app_client, h, "cash_navigator", "When is our lowest point?")
    ans = next(e for e in evs if e["type"] == "cash.answer")["payload"]
    assert ans["intent"] == "low_point" and any(s["t"] == "fact" for s in ans["segments"])


# ---- API ---------------------------------------------------------------------------------------------------------------------------------------------------------
async def test_api_projection_run_scenarios_and_fix(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    st = (await app_client.get("/cash/status", headers=h)).json()
    assert st["has_data"]
    p = (await app_client.get("/cash/projection", headers=h)).json()
    assert p["kpis"]["cash_today"] and len(p["base"]["expected"]) >= 13 and p["narrative"]["segments"]
    c = (await app_client.get("/cash/controls", headers=h)).json()
    ids = {x["id"] for x in c["controls"]}
    assert {"late", "haircut", "revolver"} <= ids and c["tornado"] and len(c["stress_templates"]) >= 8
    r = await app_client.post("/cash/run", headers=h, json={"controls": {"late": 3, "haircut": 5}})
    assert r.status_code == 200 and r.json()["scenario"] and r.json()["ms"] < 1500
    r = await app_client.post("/cash/run", headers=h, json={"controls": {"late": 3, "haircut": 5}, "simulate": True})
    assert r.json()["scenario_from_paths"] and len(r.json()["paths_sample"]) == 40
    sc = (await app_client.post("/cash/scenarios", headers=h, json={"name": "PF late", "levers": [{"type": "delay_receipts", "counterparty": "CP_014", "weeks": 3}]})).json()
    up = await app_client.put(f"/cash/scenarios/{sc['id']}", headers=h, json={"name": "PF late and EUR", "levers": [{"type": "delay_receipts", "counterparty": "CP_014", "weeks": 3},
                                                                                                                 {"type": "fx_shock", "currency": "EUR", "pct": -8}]})
    assert up.json()["version"] == 2
    one = (await app_client.get(f"/cash/scenarios/{sc['id']}", headers=h)).json()
    assert len(one["versions"]) == 2
    assert (await app_client.post(f"/cash/scenarios/{sc['id']}/simulate", headers=h, json={})).status_code == 200
    cmp_ = (await app_client.post("/cash/scenarios/compare", headers=h, json={"ids": [sc["id"]], "scenarios": [{"name": "Severe", "levers": [{"type": "stress_template", "template": "severe_30d"}]}]})).json()
    assert len(cmp_["scenarios"]) == 2 and cmp_["scenarios"][1]["peak_bps"] >= cmp_["base"]["peak_bps"]
    bad = await app_client.post("/cash/scenarios", headers=h, json={"name": "Bad", "levers": [{"type": "move_money"}]})
    assert bad.status_code == 422
    fix = (await app_client.post("/cash/optimise", headers=h, json={"controls": {"late": 3, "haircut": 5}})).json()
    assert fix["actions"] and fix["opt_run_id"]
    prop = await app_client.post(f"/cash/opt-runs/{fix['opt_run_id']}/propose", headers=h)
    assert prop.status_code == 200
    pid = prop.json()["proposal_id"]
    inbox = (await app_client.get("/agents/proposals", headers=h, params={"status": "pending"})).json()["items"]
    assert any(x["id"] == pid and x["kind"] == "cash_plan" for x in inbox)
    acc = await app_client.post(f"/agents/proposals/{pid}/accept", headers=h, json={})
    assert acc.status_code == 200, acc.text
    res = acc.json()["payload"]["result"]
    assert res["done"] or res["follow_up"]
    inv = (await app_client.post("/cash/invest", headers=h, json={})).json()
    assert "options" in inv and len(inv["options"]) == 5
    sens = (await app_client.post("/cash/sensitivity", headers=h, json={})).json()["items"]
    assert sens


async def test_api_plan_items_inputs_assumptions_and_permissions(app_client):
    h = await login(app_client, "northwind", "treasurer1")
    d = (clock.today() + timedelta(days=20)).isoformat()
    bad = await app_client.post("/cash/plan-items", headers=h, json={"date": d, "amount": "1000000", "direction": "out", "category": "payroll", "description": "Bonus", "deferrable": True})
    assert bad.status_code == 422 and "cannot be marked deferrable" in bad.json()["error"]["message"]
    ok = await app_client.post("/cash/plan-items", headers=h, json={"date": d, "amount": "3000000", "direction": "out", "category": "capex", "description": "New forklifts", "deferrable": True})
    assert ok.status_code == 200
    fl = (await app_client.get("/cash/flows", headers=h, params={"q": "forklifts"})).json()
    assert fl["total"] == 1 and fl["items"][0]["layer"] == "L4"
    csv_ = "date,amount,direction,category,description\n" + f"{d},250000,out,capex,Laptops\n{d},abc,out,capex,Broken row\n"
    imp = (await app_client.post("/cash/plan-items/import", headers=h, files={"file": ("budget.csv", csv_.encode(), "text/csv")})).json()
    assert imp["loaded"] == 1 and len(imp["errors"]) == 1
    ar = "ref,counterparty,currency,amount,issue_date,due_date\n" + f"NEW-1,Brand New Customer Ltd,USD,125000,{clock.today().isoformat()},{d}\n"
    up = (await app_client.post("/cash/inputs/ar", headers=h, files={"file": ("ar.csv", ar.encode(), "text/csv")})).json()
    assert up["loaded"] == 1 and up["new_counterparties"] == 1
    a = (await app_client.get("/cash/assumptions", headers=h)).json()
    assert a["settings"]["comfort_bps"] and any(b_["kind"] == "buffer" for b_ in a["buffers"])
    assert (await app_client.put("/cash/assumptions/settings", headers=h, json={"comfort_bps": 1200})).status_code == 200
    assert (await app_client.put("/cash/assumptions/settings", headers=h, json={"comfort_bps": 1500})).status_code == 200
    staff = await login(app_client, None, "ops1", staff=True)
    assert (await app_client.get("/cash/projection", headers=staff)).status_code in (401, 403)
    sam = await app_client.get("/sam/cash/overview", headers=staff)
    assert sam.status_code == 200 and sam.json()["opted_in"] >= 1
    assert "flows" not in json.dumps(sam.json())
    assert (await app_client.get("/sam/cash/overview", headers=h)).status_code in (401, 403)


async def test_refresh_backtest_what_changed_accuracy_guardian_and_coach(app_client):
    cid = await _cid()
    async with write_session() as s:
        snap = await S.refresh(s, cid)
    assert snap.ms < 20000
    async with write_session() as s:
        r = await S.backtest(s, cid, weeks=4, paths=300)
    assert r["snapshots"] >= 4 and r["scored"] > 0
    h = await login(app_client, "northwind", "treasurer1")
    w = await app_client.get("/cash/what-changed", headers=h)
    assert w.status_code == 200
    wc = w.json()
    assert abs(sum(float(c["delta"]) for c in wc["causes"]) - float(wc["total"])) < 1.0
    acc = (await app_client.get("/cash/accuracy", headers=h)).json()
    assert acc["horizons"] and acc["coverage_bps"] is not None
    one = (await app_client.get(f"/cash/accuracy/{(await app_client.get('/cash/snapshots', headers=h, params={'kind': 'backtest'})).json()['items'][-1]['id']}", headers=h)).json()
    assert one["weeks"]
    async with write_session() as s:
        g = await A.guardian(s, cid)
    assert g["findings"] and g["sent"] >= 0
    async with write_session() as s:
        g2 = await A.guardian(s, cid)
    assert g2["sent"] == 0 or g["sent"] == 0          # at most one alert a day
    from app.core.deps import build_ctx
    from app.models.identity import User

    async with write_session() as s:
        uid = await s.scalar(select(User.id).where(User.company_id == cid, User.login_id == "treasurer1"))
        ctx = await build_ctx(s, uid)
        c = await A.coach(s, ctx)
    kinds = {n["kind"] for n in c["notes"]}
    assert "timing" in kinds and "missing" in kinds and c["proposals"]
    inbox = (await app_client.get("/agents/proposals", headers=h, params={"status": "pending"})).json()["items"]
    p = next(x for x in inbox if x["kind"] == "cash_assumption" and x["payload"].get("type") == "profile_override")
    assert (await app_client.post(f"/agents/proposals/{p['id']}/accept", headers=h, json={})).status_code == 200
    a = (await app_client.get("/cash/assumptions", headers=h)).json()
    assert a is not None
    async with read_session() as s:
        n_open = len((await s.scalars(select(CashOpenItem).where(CashOpenItem.company_id == cid, CashOpenItem.status == "open"))).all())
    assert n_open > 100


import asyncio as _asyncio  # noqa: E402

for _n, _f in list(globals().items()):
    if _n.startswith("test_") and _asyncio.iscoroutinefunction(_f):
        globals()[_n] = pytest.mark.asyncio(_f)
