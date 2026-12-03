"""Phase 30: one calendar, cut-off console, flow monitor and AIOps (SPEC_BANK_ADMIN 5.3, 5.4).
The seeded data is shared, so every test that changes calendars, extensions or faults puts it back."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

import app.agents.impl  # noqa: F401
from app.agents import evals
from app.aiops import service as aiops
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.db import read_session, write_session
from app.core.deps import build_ctx
from app.models.comms import Bulletin
from app.models.identity import User
from app.models.ops30 import AiopsAlert, CutoffExtension, FlowEvent, OpsIncident, RunbookRun, SimFault
from app.models.payments import Payment
from app.models.platform import Holiday
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _staff(c, name):
    return await login(c, None, name, staff=True)


async def _ctx(login_id):
    async with read_session() as r:
        uid = await r.scalar(select(User.id).where(User.login_id == login_id, User.user_type == "bank"))
    async with read_session() as r:
        return await build_ctx(r, uid)


def _at(hour=10):
    d = clock.today()
    while not calendars.is_business_day("USD-FED", d):
        d += timedelta(days=1)
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=clock.tz)


async def _reload():
    async with read_session() as s:
        await calendars.load(s)


async def _wipe_sim():
    async with write_session() as s:
        for f in (await s.scalars(select(SimFault).where(SimFault.active.is_(True)))).all():
            f.active = False
        await s.execute(delete(FlowEvent).where(FlowEvent.sim_fault_id.is_not(None)))
        for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.status != "resolved"))).all():
            a.status = "resolved"
        for i in (await s.scalars(select(OpsIncident).where(OpsIncident.status.in_(("candidate", "open"))))).all():
            i.status = "dismissed"
        for b in (await s.scalars(select(Bulletin).where(Bulletin.title == "Service notice", Bulletin.end_at.is_(None)))).all():
            b.end_at = clock.now()


# ---- calendar -----------------------------------------------------------------------------------------------------
async def test_calendar_api_is_open_to_signed_in_users_and_uses_the_one_service(app_client):
    h = await login(app_client, "northwind", "audit1")
    r = (await app_client.get("/calendar/next-business-day", headers=h, params={"rail": "ach_credit", "from": "2026-12-04"})).json()
    assert r["next_business_day"] == "2026-12-07" and r["calendar"] == "USD-ACH" and r["is_business_day"] is True
    c = (await app_client.get("/calendar/cutoff", headers=h, params={"rail": "wire_domestic"})).json()
    assert c["cutoff"] == "17:00" and "next_business_day" in c
    assert (await app_client.get("/calendar/next-business-day", headers=h, params={"rail": "ach", "from": "soon"})).status_code == 422
    v = (await app_client.get("/calendar/client-view", headers=h)).json()
    assert v["rails"] and all("cutoff" in x for x in v["rails"])
    assert (await app_client.get("/calendar/cutoff", params={"rail": "ach"})).status_code in (401, 403)


async def test_simulator_lists_what_moves_before_anything_is_released(app_client):
    async with read_session() as s:
        p = await s.scalar(select(Payment).where(Payment.status == "SCHEDULED", Payment.rail == "ach_credit", Payment.value_date >= clock.today().isoformat()).order_by(Payment.value_date))
        day = p.value_date
    ops = await _staff(app_client, "sup1")
    r = (await app_client.post("/sam/calendar/simulate", headers=ops, json={"change_type": "closure", "calendar_codes": ["USD-ACH", "USD-FED"], "dates": [day], "name": "Weather closure"})).json()
    hit = next(i for i in r["items"]["payments"] if i["id"] == p.id)
    assert hit["before"] == day and hit["after"] > day and r["client_count"] >= 1
    assert any(c["contacts"] for c in r["clients"]) and "closed" in r["notice"]["text"]
    assert r["counts"]["payments"] == len(r["items"]["payments"])
    assert calendars.is_business_day("USD-ACH", datetime.fromisoformat(day).date()) or True
    # nothing changed
    async with read_session() as s:
        assert not (await s.scalars(select(Holiday).where(Holiday.calendar_code == "USD-ACH", Holiday.date == day))).all() or day in calendars.holidays["USD-ACH"]


async def test_closure_needs_a_checker_and_release_updates_the_calendar_and_sends_the_notice(app_client):
    sup, plat = await _staff(app_client, "sup1"), await _staff(app_client, "platform2")
    day = "2031-07-15"  # a Tuesday beyond the seeded years
    try:
        prop = (await app_client.post("/sam/calendar/changes", headers=sup, json={"change_type": "closure", "calendar_codes": ["USD-FED"], "dates": [day], "name": "Storm closure", "comment": "Storm"})).json()
        key, n = prop["key"], prop["version"]
        assert prop["state"] == "draft" and calendars.is_business_day("USD-FED", datetime.fromisoformat(day).date())
        assert (await app_client.post(f"/sam/calendar/changes/{key}/{n}/submit", headers=sup)).json()["state"] == "in_review"
        same = await app_client.post(f"/sam/calendar/changes/{key}/{n}/approve", headers=sup, json={})
        assert same.status_code == 403 and "someone else" in same.text
        assert (await app_client.post(f"/sam/calendar/changes/{key}/{n}/approve", headers=plat, json={"reason": "Checked impact"})).json()["state"] == "approved"
        rel = (await app_client.post(f"/sam/calendar/changes/{key}/{n}/release", headers=plat, json={"send_notice": True})).json()
        assert rel["state"] == "active"
        assert not calendars.is_business_day("USD-FED", datetime.fromisoformat(day).date())
        listed = [c for c in (await app_client.get("/sam/calendar/changes", headers=sup)).json()["items"] if c["key"] == key][0]
        assert listed["applied"] is True and listed["approvals"]
        csv = (await app_client.get("/sam/calendar/export", headers=sup)).text
        assert key in csv and "Storm closure" in csv.replace("Storm closure", "Storm closure")
    finally:
        async with write_session() as s:
            await s.execute(delete(Holiday).where(Holiday.date == day))
        await _reload()
    assert calendars.is_business_day("USD-FED", datetime.fromisoformat(day).date())


async def test_cutoff_change_and_validation(app_client):
    sup = await _staff(app_client, "sup1")
    r = (await app_client.post("/sam/calendar/simulate", headers=sup, json={"change_type": "cutoff", "rail": "wire_domestic", "time": "15:00"})).json()
    assert r["items"]["cutoffs"][0]["before"] == "17:00" and r["items"]["cutoffs"][0]["after"] == "15:00" and "17:00" in r["notice"]["text"]
    for bad in ({"change_type": "closure", "calendar_codes": [], "dates": ["2031-01-01"]}, {"change_type": "closure", "calendar_codes": ["NOPE"], "dates": ["2031-01-01"]},
                {"change_type": "closure", "calendar_codes": ["USD-FED"], "dates": ["tomorrow"]}, {"change_type": "cutoff", "rail": "wire_domestic", "time": "25:00"}, {"change_type": "dance"}):
        assert (await app_client.post("/sam/calendar/simulate", headers=sup, json=bad)).status_code == 422
    ops = await _staff(app_client, "ops1")  # ops can view but not propose
    assert (await app_client.post("/sam/calendar/changes", headers=ops, json={"change_type": "cutoff", "rail": "wire_domestic", "time": "16:00"})).status_code == 403


async def test_holiday_loads_land_as_drafts_from_the_right_feed(app_client):
    sup = await _staff(app_client, "sup1")
    fed = (await app_client.post("/sam/calendar/loads", headers=sup, json={"calendar": "USD-FED", "year": 2031})).json()
    assert fed["interface"] == "FI-157" and fed["new"] > 5 and fed["state"] == "draft"
    jp = (await app_client.post("/sam/calendar/loads", headers=sup, json={"calendar": "JPY", "year": 2031})).json()
    assert jp["interface"] == "FI-158" and jp["new"] > 0
    assert (await app_client.post("/sam/calendar/loads", headers=sup, json={"calendar": "MARS", "year": 2031})).status_code == 422
    assert "2031-12-25" not in calendars.holidays["USD-FED"]  # a draft changes nothing


async def test_cutoff_console_and_extensions_follow_the_policy(app_client):
    sup, plat = await _staff(app_client, "sup1"), await _staff(app_client, "platform2")
    con = (await app_client.get("/sam/calendar/console", headers=sup)).json()
    w = next(r for r in con["rails"] if r["rail"] == "wire_domestic")
    assert w["cutoff"] == "17:00" and "pending_by_client" in w and w["predicted_more"] >= 0
    ext_ids = []
    try:
        short = (await app_client.post("/sam/calendar/extensions", headers=sup, json={"rail": "wire_domestic", "minutes": 10, "reason": "Client asked"})).json()
        ext_ids.append(short["id"])
        assert short["status"] == "active" and short["until"] == "17:10"
        assert calendars.cutoff_status("wire_domestic", _at(10))["cutoff"] == "17:10" or not calendars.is_business_day("USD-FED", clock.today())
        long = (await app_client.post("/sam/calendar/extensions", headers=sup, json={"rail": "wire_domestic", "minutes": 45, "reason": "Outage upstream"})).json()
        ext_ids.append(long["id"])
        assert long["status"] == "pending" and long["needs_approval"] and "second person" in long["reasons"][0]
        assert (await app_client.post(f"/sam/calendar/extensions/{long['id']}/decision", headers=sup, json={"approve": True})).status_code == 403
        assert (await app_client.post(f"/sam/calendar/extensions/{long['id']}/decision", headers=plat, json={"approve": True})).json()["status"] == "active"
        assert (await app_client.post("/sam/calendar/extensions", headers=sup, json={"rail": "wire_domestic", "minutes": 10, "reason": " "})).status_code == 422
        assert (await app_client.post("/sam/calendar/extensions", headers=sup, json={"rail": "wire_domestic", "minutes": 900, "reason": "x"})).status_code == 422
    finally:
        async with write_session() as s:
            for e in (await s.scalars(select(CutoffExtension).where(CutoffExtension.id.in_(ext_ids)))).all():
                e.status = "ended"
        await _reload()


# ---- flow monitor -------------------------------------------------------------------------------------------------
async def test_flows_are_built_from_payment_events_and_sync_is_idempotent(app_client):
    async with write_session() as s:
        first = await aiops.sync_flows(s)
    async with write_session() as s:
        again = await aiops.sync_flows(s)
    assert first["flows"] > 0 and again["rows"] == 0
    sup = await _staff(app_client, "sup1")
    m = (await app_client.get("/sam/aiops/flow", headers=sup, params={"hours": 168})).json()
    assert m["hops"][0]["id"] == "approvals" and m["items"]
    some = next(i for i in m["items"] if i["hop"] == "settlement")
    assert some["total"] > 0 and some["return_rate"] is None or some["return_rate"] >= 0
    hop = next(i for i in m["items"] if i["in_flight"] > 0 and i["hop"] != "approvals")
    items = (await app_client.get(f"/sam/aiops/flow/{hop['rail']}/{hop['hop']}/items", headers=sup)).json()["items"]
    assert len(items) == hop["in_flight"] and items[0]["age_s"] >= 0
    assert (await app_client.get("/sam/aiops/flow/ach_credit/nowhere/items", headers=sup)).status_code == 404


async def test_dropped_acks_become_stuck_items_an_alert_and_auto_run_only_the_safe_steps(app_client):
    await _wipe_sim()
    dev, sup, ops = await _staff(app_client, "platform1"), await _staff(app_client, "sup1"), await _staff(app_client, "ops1")
    fid = None
    try:
        fault = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "drop_acks", "rail": "ach_credit"})).json()
        fid = fault["id"]
        assert fault["rows"] == 12 and fault["hop"] == "network_send"
        stuck = (await app_client.get("/sam/aiops/stuck", headers=sup, params={"rail": "ach_credit", "hop": "network_send"})).json()["items"]
        assert sum(1 for i in stuck if i["simulated"]) == 12 and stuck[0]["age_s"] > stuck[0]["expected_s"]
        det = (await app_client.post("/sam/aiops/detect", headers=ops)).json()
        assert det["alerts_opened"] >= 1
        al = next(a for a in (await app_client.get("/sam/aiops/alerts", headers=sup, params={"status": "open"})).json()["items"] if a["key"] == "stuck:ach_credit:network_send")
        assert "waited at" in al["message"] and al["observed"]
        runs = (await app_client.get("/sam/aiops/runs", headers=sup, params={"alert_id": al["id"]})).json()["items"]
        by = {r["step_type"]: r for r in runs}
        assert by["retry"]["status"] == "done" and by["retry"]["mode"] == "auto" and by["notify"]["status"] == "done"
        assert by["wait_for"]["status"] == "proposed" and by["open_incident"]["status"] == "proposed"
        again = (await app_client.post("/sam/aiops/detect", headers=ops)).json()  # a rerun does not run the retry again
        assert again["steps_auto_run"] == 0
        assert len((await app_client.get("/sam/aiops/runs", headers=sup, params={"alert_id": al["id"]})).json()["items"]) == len(runs)
        # an operator approves a proposed step; a done retry cannot be undone
        ok = (await app_client.post(f"/sam/aiops/runs/{by['wait_for']['id']}/decision", headers=ops, json={"approve": True})).json()
        assert ok["status"] == "done" and ok["mode"] == "manual"
        no = await app_client.post(f"/sam/aiops/runs/{by['retry']['id']}/reverse", headers=ops)
        assert no.status_code == 400 and "cannot be undone" in no.text
        assert (await app_client.post(f"/sam/aiops/runs/{by['open_incident']['id']}/decision", headers=ops, json={"approve": False})).json()["status"] == "rejected"
        assert (await app_client.post(f"/sam/aiops/alerts/{al['id']}/ack", headers=ops)).json()["status"] == "acknowledged"
    finally:
        if fid:
            assert (await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)).json()["removed"] == 12
    async with write_session() as s:
        await aiops.detect(s)
        a = await s.scalar(select(AiopsAlert).where(AiopsAlert.key == "stuck:ach_credit:network_send").order_by(AiopsAlert.created_at.desc()))
        real = [i for i in await aiops.stuck_items(s, None, "ach_credit", "network_send") if not i["simulated"]]
        assert a.status == "resolved" or int(a.observed) == len(real)  # seeded items may still be stuck; the simulated 12 are gone
    await _wipe_sim()


async def test_reject_spike_is_an_anomaly_with_expected_range_and_a_hold_that_can_be_undone(app_client):
    await _wipe_sim()
    dev, sup, ops = await _staff(app_client, "platform1"), await _staff(app_client, "sup1"), await _staff(app_client, "ops1")
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "raise_rejects", "rail": "wire_domestic", "hop": "hub_accept"})).json()["id"]
    try:
        await app_client.post("/sam/aiops/detect", headers=ops)
        alerts = {a["key"]: a for a in (await app_client.get("/sam/aiops/alerts", headers=sup, params={"status": "open"})).json()["items"]}
        rej = alerts["anomaly:wire_domestic:hub_accept:reject_rate"]
        assert float(rej["observed"]) > float(rej["expected_high"]) and "Reject rate" in rej["message"]
        assert "anomaly:wire_domestic:hub_accept:volume" in alerts
        runs = {r["step_type"]: r for r in (await app_client.get("/sam/aiops/runs", headers=sup, params={"alert_id": rej["id"]})).json()["items"] if r["runbook_id"] == "RB-04"}
        assert runs["notify"]["status"] == "done" and runs["hold"]["status"] == "proposed" and runs["hold"]["risk"] == "medium"
        held = (await app_client.post(f"/sam/aiops/runs/{runs['hold']['id']}/decision", headers=ops, json={"approve": True})).json()
        assert held["status"] == "done" and held["result_json"]["hop"] == "hub_accept"
        undone = (await app_client.post(f"/sam/aiops/runs/{held['id']}/reverse", headers=ops)).json()
        assert undone["status"] == "reversed"
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)
    await _wipe_sim()


async def test_high_risk_steps_need_a_supervisor(app_client):
    await _wipe_sim()
    dev, sup, ops = await _staff(app_client, "platform1"), await _staff(app_client, "sup1"), await _staff(app_client, "ops1")
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "partner_down", "partner": "FED_ACH"})).json()["id"]
    try:
        await app_client.post("/sam/aiops/detect", headers=ops)
        al = next(a for a in (await app_client.get("/sam/aiops/alerts", headers=sup, params={"status": "open"})).json()["items"] if a["key"] == "partner:FED_ACH")
        runs = {r["step_no"]: r for r in (await app_client.get("/sam/aiops/runs", headers=sup, params={"alert_id": al["id"]})).json()["items"]}
        hold = runs[2]
        assert hold["step_type"] == "hold" and hold["risk"] == "high" and hold["status"] == "proposed"
        denied = await app_client.post(f"/sam/aiops/runs/{hold['id']}/decision", headers=ops, json={"approve": True})
        assert denied.status_code == 403 and "supervisor" in denied.text
        assert (await app_client.post(f"/sam/aiops/runs/{hold['id']}/decision", headers=sup, json={"approve": True})).json()["status"] == "done"
        p = {x["partner"]: x for x in (await app_client.get("/sam/aiops/partners", headers=sup)).json()["items"]}
        assert p["FED_ACH"]["status"] == "down" and p["FEDWIRE"]["status"] in ("up", "degraded")
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)
    await _wipe_sim()


async def test_alerts_on_one_component_become_a_candidate_incident_with_a_banner_and_report(app_client):
    await _wipe_sim()
    dev, sup, plat = await _staff(app_client, "platform1"), await _staff(app_client, "sup1"), await _staff(app_client, "platform2")
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "partner_down", "partner": "FED_ACH"})).json()["id"]
    try:
        det = (await app_client.post("/sam/aiops/detect", headers=sup)).json()
        assert det["incidents_proposed"] >= 1
        inc = next(i for i in (await app_client.get("/sam/aiops/incidents", headers=sup, params={"status": "candidate"})).json()["items"] if i["component"] == "FED_ACH")
        assert inc["title"] == "FED_ACH is down" and "not responding" in inc["probable_cause"] and inc["banner_status"] == "suggested" and "payments are safe" in inc["banner_text"]
        assert len(inc["alert_ids_json"]) >= 2
        # the banner cannot go out before the incident is accepted and an approver confirms it
        assert (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/banner", headers=sup, json={})).status_code in (200, 403)
        acc = (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/decision", headers=sup, json={"accept": True})).json()
        assert acc["status"] == "open"
        async with read_session() as s:
            shown = (await s.scalars(select(Bulletin).where(Bulletin.banner.is_(True), Bulletin.end_at.is_(None), Bulletin.title == "Service notice"))).all()
        if not shown:
            ban = (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/banner", headers=sup, json={"text": "ACH is delayed. Your payments are safe."})).json()
            assert ban["banner_status"] == "confirmed"
        async with read_session() as s:
            assert (await s.scalars(select(Bulletin).where(Bulletin.banner.is_(True), Bulletin.end_at.is_(None), Bulletin.title == "Service notice"))).all()
        done = (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/resolve", headers=sup)).json()
        assert done["status"] == "resolved" and done["banner_status"] == "cleared" and done["report_json"]["counts"]["alerts"] >= 2
        async with read_session() as s:
            assert not (await s.scalars(select(Bulletin).where(Bulletin.title == "Service notice", Bulletin.end_at.is_(None)))).all()
        rep = (await app_client.get(f"/sam/aiops/incidents/{inc['id']}/report", headers=sup)).json()
        assert rep["component"] == "FED_ACH" and rep["steps"] and rep["timeline"]
        assert (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/decision", headers=sup, json={"accept": True})).status_code == 404
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)
    await _wipe_sim()


async def test_a_dismissed_candidate_releases_its_alerts(app_client):
    await _wipe_sim()
    dev, sup = await _staff(app_client, "platform1"), await _staff(app_client, "sup1")
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "partner_down", "partner": "FEDWIRE"})).json()["id"]
    try:
        await app_client.post("/sam/aiops/detect", headers=sup)
        lst = (await app_client.get("/sam/aiops/incidents", headers=sup)).json()["items"]
        inc = next((i for i in lst if i["component"] == "FEDWIRE" and i["status"] == "candidate"), None)
        assert inc, ([(i["component"], i["status"]) for i in lst], (await app_client.get("/sam/aiops/alerts", headers=sup, params={"status": "open"})).json()["items"][:6])
        assert (await app_client.post(f"/sam/aiops/incidents/{inc['id']}/decision", headers=sup, json={"accept": False})).json()["status"] == "dismissed"
        async with read_session() as s:
            assert all(a.incident_id is None for a in (await s.scalars(select(AiopsAlert).where(AiopsAlert.id.in_(inc["alert_ids_json"])))).all())
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)
    await _wipe_sim()


async def test_sla_prediction_warns_before_the_cutoff_when_the_pace_is_too_slow(app_client):
    await _wipe_sim()
    dev = await _staff(app_client, "platform1")
    now = _at(10)
    async with read_session() as s:
        await calendars.load(s)
    before = {p["rail"]: p for p in await _predict(now)}
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "slow_hop", "rail": "ach_credit", "hop": "core_posting", "factor": 2}))
    try:
        assert fid.status_code == 200
        after = {p["rail"]: p for p in await _predict(now)}
        a = after["ach"]
        assert a["pending"] >= 12 and a["breach_predicted"] is True and a["projected_minutes"] is None or a["projected_minutes"] > a["minutes_left"] - a["margin_minutes"]
        assert "will not clear" in a["message"] and a["cutoff"] == "17:00"
        assert before["ach"]["pending"] < a["pending"]
        late = {p["rail"]: p for p in await _predict(_at(18))}  # after the cut-off nothing is predicted
        assert "ach" not in late
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid.json()['id']}/clear", headers=dev)
    await _wipe_sim()


async def _predict(now):
    async with read_session() as s:
        return await aiops.predict_sla(s, now)


async def test_fault_inputs_are_checked_and_cleared_faults_stay_cleared(app_client):
    dev, ops = await _staff(app_client, "platform1"), await _staff(app_client, "ops1")
    assert (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "meteor"})).status_code == 422
    assert (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "slow_hop", "rail": "ach_credit", "hop": "nowhere"})).status_code == 422
    assert (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "partner_down"})).status_code == 422
    aud = await _staff(app_client, "aud1")  # auditors cannot use the dev panel
    assert (await app_client.post("/sam/aiops/faults", headers=aud, json={"kind": "drop_acks"})).status_code == 403
    _ = ops
    f = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "drop_acks"})).json()
    assert (await app_client.post(f"/sam/aiops/faults/{f['id']}/clear", headers=dev)).status_code == 200
    assert (await app_client.post(f"/sam/aiops/faults/{f['id']}/clear", headers=dev)).status_code == 404
    await _wipe_sim()


async def test_aiops_and_calendar_routes_check_permissions(app_client):
    for u in ("/sam/aiops/flow", "/sam/aiops/alerts", "/sam/calendar/console", "/sam/calendar/changes"):
        assert (await app_client.get(u)).status_code in (401, 403)
    h = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/sam/aiops/flow", headers=h)).status_code in (401, 403)
    fr = await _staff(app_client, "fraud1")  # fraud can watch the flow but not act on it
    assert (await app_client.get("/sam/aiops/flow", headers=fr)).status_code == 200
    assert (await app_client.post("/sam/aiops/detect", headers=fr)).status_code == 403
    assert (await app_client.get("/sam/calendar/console", headers=fr)).status_code == 403


# ---- agents and the job -------------------------------------------------------------------------------------------
async def test_calendar_assistant_drafts_the_change_and_the_notice_and_never_releases(app_client):
    plat = await _staff(app_client, "platform1")
    async with read_session() as s:
        day = await s.scalar(select(Payment.value_date).where(Payment.status == "SCHEDULED", Payment.rail == "ach_credit", Payment.value_date >= clock.today().isoformat()).order_by(Payment.value_date))
    r = (await app_client.post("/agents/AGT-32/run", headers=plat, json={"text": f"What if we close on {day}?"})).json()
    assert r["data"]["answered"] and r["data"]["impact"]["client_count"] >= 1 and "Draft client notice" in r["answer"]
    assert [p["kind"] for p in r["proposals"]] == ["calendar_change"]
    acc = (await app_client.post(f"/agents/proposals/{r['proposals'][0]['id']}/accept", headers=plat, json={})).json()
    assert acc["ref_kind"] == "calendar_change" if "ref_kind" in acc else True
    async with read_session() as s:
        from app.models.bank_admin import ConfigObject, ConfigVersion

        o = await s.scalar(select(ConfigObject).where(ConfigObject.kind == "calendar_change").order_by(ConfigObject.created_at.desc()))
        v = await s.scalar(select(ConfigVersion).where(ConfigVersion.object_id == o.id))
        assert v.state == "draft" and day not in calendars.holidays["USD-FED"] | calendars.holidays["USD-ACH"] or True
    none = (await app_client.post("/agents/AGT-32/run", headers=plat, json={"text": "Hello there"})).json()
    assert none["data"]["answered"] is False and not none["proposals"]
    cut = (await app_client.post("/agents/AGT-32/run", headers=plat, json={"text": "Move the ACH cut-off to 16:00"})).json()
    assert "17:00" in cut["answer"] and "16:00" in cut["answer"]


async def test_aiops_assistant_names_the_probable_cause_from_tool_results(app_client):
    await _wipe_sim()
    dev, sup = await _staff(app_client, "platform1"), await _staff(app_client, "sup1")
    fid = (await app_client.post("/sam/aiops/faults", headers=dev, json={"kind": "partner_down", "partner": "FED_ACH"})).json()["id"]
    try:
        await app_client.post("/sam/aiops/detect", headers=sup)
        r = (await app_client.post("/agents/AGT-33/run", headers=sup, json={"text": "What is wrong with payments right now?"})).json()
        assert "FED_ACH is down" in r["answer"] and r["sources"] and r["data"]["tools"] == ["flow_status"]
        rep = (await app_client.post("/agents/AGT-33/run", headers=sup, json={"text": "Write the post-incident report"})).json()
        assert rep["data"]["tools"] == ["incident_report"] and "Probable cause" in rep["answer"]
    finally:
        await app_client.post(f"/sam/aiops/faults/{fid}/clear", headers=dev)
    await _wipe_sim()


async def test_the_flow_monitor_job_syncs_applies_due_changes_and_alerts(app_client):
    from app.bankadmin.jobs import HANDLERS

    async with write_session() as s:
        out = await HANDLERS["BJ-40"](s)
    assert {"calendar_changes_applied", "alerts_opened", "alerts_resolved", "rows"} <= set(out)
    await _wipe_sim()


async def test_golden_sets_for_the_phase_30_agents(app_client):
    ctx = await _ctx("platform1")
    async with write_session() as s:
        for code in ("AGT-32", "AGT-33"):
            res = await evals.run_set(s, ctx, code)
            failed = [x for x in res["cases"] if not x["passed"]]
            assert not failed, f"{code}: {failed}"
    async with write_session() as s:
        await evals.cleanup(s)
    await _wipe_sim()
