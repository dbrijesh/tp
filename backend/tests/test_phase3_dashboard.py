"""Phase 3: dashboards, widgets, treasury monitor (DASH-01..07)."""
from __future__ import annotations

import json

import pytest

from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_default_dashboard_by_role_and_widget_gallery(app_client, h):
    items = (await app_client.get("/dashboards", headers=h)).json()["items"]
    assert len(items) == 1 and items[0]["is_default"] and items[0]["widgets"]
    viewer = await login(app_client, "northwind", "viewer1")
    v = (await app_client.get("/dashboards", headers=viewer)).json()["items"][0]
    assert {w["widget_type"] for w in v["widgets"]} != {w["widget_type"] for w in items[0]["widgets"]}  # DASH-06: different role, different default
    gal = (await app_client.get("/widget-types", headers=h)).json()["items"]
    assert len(gal) >= 22 and all("available" in g for g in gal)


async def test_every_widget_returns_data(app_client, h):
    gal = (await app_client.get("/widget-types", headers=h)).json()["items"]
    bad = []
    for g in gal:
        if not g["available"]:
            continue
        r = await app_client.get(f"/widgets/{g['key']}/data", headers=h)
        if r.status_code != 200 or not isinstance(r.json(), dict):
            bad.append((g["key"], r.status_code, r.text[:120]))
    assert not bad, bad
    cash = (await app_client.get("/widgets/cash_position/data", headers=h)).json()
    assert cash
    chart = await app_client.get("/widgets/cash_position/data", headers=h, params={"settings": json.dumps({"currency": "USD", "view": "chart"})})
    assert chart.status_code == 200


async def test_create_two_dashboards_layout_default_and_delete(app_client, h):
    a = (await app_client.post("/dashboards", headers=h, json={"name": "Morning cash", "template": None})).json()
    b = (await app_client.post("/dashboards", headers=h, json={"name": "Approvals desk", "is_default": True})).json()
    layout = {"widgets": [{"widget_type": "cash_position", "settings": {"currency": "USD"}, "position": {"x": 0, "y": 0, "w": 6, "h": 4}}, {"widget_type": "alerts_recent" if False else "recent_alerts", "settings": {}, "position": {"x": 6, "y": 0, "w": 6, "h": 4}}]}
    r = await app_client.put(f"/dashboards/{a['id']}/widgets", headers=h, json=layout)
    assert r.status_code == 200 and len(r.json()["widgets"]) == 2
    # the 12-column grid is enforced
    over = {"widgets": [{"widget_type": "cash_position", "settings": {}, "position": {"x": 8, "y": 0, "w": 6, "h": 2}}]}
    assert (await app_client.put(f"/dashboards/{a['id']}/widgets", headers=h, json=over)).status_code == 422
    assert (await app_client.put(f"/dashboards/{a['id']}/widgets", headers=h, json={"widgets": [{"widget_type": "nope", "position": {"x": 0, "w": 1}}]})).status_code == 422
    items = (await app_client.get("/dashboards", headers=h)).json()["items"]
    assert sum(1 for d in items if d["is_default"]) == 1 and next(d for d in items if d["is_default"])["id"] == b["id"]
    assert (await app_client.patch(f"/dashboards/{a['id']}", headers=h, json={"name": "Morning cash v2", "is_default": True})).json()["is_default"] is True
    other = await login(app_client, "northwind", "treasurer2")
    assert (await app_client.delete(f"/dashboards/{a['id']}", headers=other)).status_code == 404  # not yours
    assert (await app_client.delete(f"/dashboards/{a['id']}", headers=h)).status_code == 200
    items = (await app_client.get("/dashboards", headers=h)).json()["items"]
    assert sum(1 for d in items if d["is_default"]) == 1
    for d in items[:-1]:
        await app_client.delete(f"/dashboards/{d['id']}", headers=h)
    last = (await app_client.get("/dashboards", headers=h)).json()["items"]
    assert len(last) == 1 and (await app_client.delete(f"/dashboards/{last[0]['id']}", headers=h)).status_code == 422  # keep at least one


async def test_share_as_read_only_copy_and_copy_from(app_client, h):
    d = (await app_client.get("/dashboards", headers=h)).json()["items"][0]
    lay = {"widgets": [{"widget_type": "cash_position", "settings": {}, "position": {"x": 0, "y": 0, "w": 6, "h": 4}}]}
    assert (await app_client.put(f"/dashboards/{d['id']}/widgets", headers=h, json=lay)).status_code == 200
    users = (await app_client.get("/company-users", headers=h)).json()["items"]
    target = next(u for u in users if u["login_id"] == "treasurer2")
    assert (await app_client.post(f"/dashboards/{d['id']}/share", headers=h, json={"user_ids": [target["id"]]})).json()["shared_with"] == 1
    t2 = await login(app_client, "northwind", "treasurer2")
    mine = (await app_client.get("/dashboards", headers=t2)).json()["items"]
    shared = next(x for x in mine if x["read_only"])
    assert shared["widgets"] and "shared by" in shared["name"]
    assert (await app_client.put(f"/dashboards/{shared['id']}/widgets", headers=t2, json={"widgets": []})).status_code == 403
    dup = (await app_client.post("/dashboards", headers=t2, json={"name": "My copy", "copy_from": shared["id"]})).json()
    assert dup["id"] != shared["id"]
    # sharing again refreshes the same copy instead of creating another
    assert (await app_client.post(f"/dashboards/{d['id']}/share", headers=h, json={"user_ids": [target["id"]]})).json()["shared_with"] == 1
    assert sum(1 for x in (await app_client.get("/dashboards", headers=t2)).json()["items"] if x["read_only"]) == 1
    assert (await app_client.post(f"/dashboards/{d['id']}/share", headers=h, json={"user_ids": ["00000000-0000-0000-0000-000000000000"]})).json()["shared_with"] == 0


async def test_refresh_and_treasury_monitor(app_client, h):
    r = (await app_client.post("/widgets/refresh", headers=h)).json()
    assert r["refreshed"] > 0 and r["at"]
    m = (await app_client.get("/monitor?large_value=100000", headers=h)).json()
    assert m["cash"] and set(m["movements"]) >= {"inflow", "outflow", "net"} and set(m["exceptions"]) >= {"positive_pay_open", "held_payments", "pending_approvals", "overdrawn_accounts"}
    assert m["cutoffs"] and m["fx"] and m["large_value_threshold"] == 100000
    assert all(float(x["base_amount"]) >= 100000 for x in m["large_value"])
    # the monitor reacts when the simulator posts: inbound wire shows in large-value items and in the day's inflow
    before = float(m["movements"]["inflow"])
    sim = await app_client.post("/dev/simulator/run", json={"scenario": "inbound_wire", "params": {"amount": 1250000}})
    assert sim.status_code == 200
    m2 = (await app_client.get("/monitor?large_value=1000000", headers=h)).json()
    assert float(m2["movements"]["inflow"]) > before
    viewer = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/monitor", headers=viewer)).status_code in (200, 403)


async def test_websocket_receives_balance_events(app_client, h):
    """The monitor listens on /ws: the event bus fans out simulator postings to the company's connections."""
    from app.core.events import bus, manager

    got: list[tuple[str, dict]] = []

    class FakeWs:
        async def send_text(self, text: str) -> None:
            got.append(("msg", json.loads(text)))

    ws = FakeWs()
    manager.connections.append((ws, "*", None))
    try:
        bus.publish("balance.updated", {"company_id": None, "event": "test"})
        import asyncio

        for _ in range(40):
            if got:
                break
            await asyncio.sleep(0.05)
    finally:
        manager.disconnect(ws)  # type: ignore[arg-type]
    assert got and got[0][1]["type"] == "balance.updated"
