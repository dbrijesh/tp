"""A dashboard that holds an assistant's chart can be edited and saved again, and a bad chart spec is refused."""
import pytest

from tests.conftest import login


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_chart_widget_survives_a_layout_save(app_client, h):
    c = app_client
    spec = {"type": "kpi", "title": "Payments", "takeaway": "Count of payments.", "query": {"model": "payments", "measures": ["count"]}, "encodings": {"value": "count"}}
    await c.get("/dashboards", headers=h)  # creates the role default first, so the test dashboard is not the only one and can be deleted
    d = (await c.post("/dashboards", headers=h, json={"name": "Chart test"})).json()
    try:
        pos = {"x": 0, "y": 0, "w": 6, "h": 3}
        ok = await c.put(f"/dashboards/{d['id']}/widgets", headers=h, json={"widgets": [{"widget_type": "chart_spec", "settings": spec, "position": pos}]})
        assert ok.status_code == 200, ok.text
        bad = await c.put(f"/dashboards/{d['id']}/widgets", headers=h, json={"widgets": [{"widget_type": "chart_spec", "settings": {**spec, "takeaway": ""}, "position": pos}]})
        assert bad.status_code == 422
        r = await c.post("/charts/render", headers=h, json={"spec": spec})
        assert r.status_code == 200 and r.json()["data"]["rows"]
    finally:
        assert (await c.delete(f"/dashboards/{d['id']}", headers=h)).status_code in (200, 204)
