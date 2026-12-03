"""The schedule form on the report catalogue posts what the API accepts."""
import pytest

from tests.conftest import login


@pytest.fixture(scope="module")
async def h(app_client):
    return await login(app_client, "northwind", "treasurer1")


async def test_schedule_pause_and_remove(app_client, h):
    c = app_client
    cat = (await c.get("/reports/catalog", headers=h)).json()["items"]
    r = next(x for x in cat if x["status"] != "no_source" and x["schedulable"] and "summary" in x["variants"])
    s = await c.post("/report-subscriptions", headers=h, json={"report_id": r["id"], "variant": "summary", "params": {"date_range": {"preset": "last_30"}}, "frequency": "business_days", "time_of_day": "07:00", "format": "pdf", "delivery": ["inbox"]})
    assert s.status_code == 200, s.text
    sid = s.json()["id"]
    try:
        assert (await c.post(f"/report-subscriptions/{sid}/active?active=false", headers=h)).json()["active"] is False
        assert (await c.post(f"/report-subscriptions/{sid}/active?active=true", headers=h)).json()["next_run_at"]
    finally:
        assert (await c.delete(f"/report-subscriptions/{sid}", headers=h)).status_code in (200, 204)
