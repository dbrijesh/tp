"""SAM-103/116/118/120: system parameters, version information and cache clearing."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from app.core.db import write_session
from app.models.fileops import ConfigChange
from app.models.sam import SystemParam
from app.sam import params
from tests.conftest import login

KEY = "session.idle_timeout_seconds"


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"maker": await login(app_client, None, "platform1", staff=True), "checker": await login(app_client, None, "spec1", staff=True), "client": await login(app_client, "northwind", "treasurer1")}


def test_catalogue_is_sound():
    cat = params.catalogue()
    assert KEY in cat and all({"type", "default", "description", "owner", "restart"} <= set(v) for v in cat.values())
    for k, v in cat.items():
        assert params.validate(k, v["default"]) == v["default"], k                                                                  # every default is inside its own limits


async def test_parameter_change_flow(app_client, hs):
    c = app_client
    assert (await c.get("/sam/system/params", headers=hs["client"])).status_code == 403
    items = {i["key"]: i for i in (await c.get("/sam/system/params", headers=hs["maker"])).json()["items"]}
    assert items[KEY]["value"] == 900 and items[KEY]["changed"] is False
    assert (await c.post(f"/sam/system/params/{KEY}", headers=hs["maker"], json={"value": "5"})).status_code in (400, 422)                  # below the minimum
    assert (await c.post(f"/sam/system/params/{KEY}", headers=hs["maker"], json={"value": "abc"})).status_code in (400, 422)
    assert (await c.post("/sam/system/params/nope", headers=hs["maker"], json={"value": "1"})).status_code == 404
    assert (await c.post(f"/sam/system/params/{KEY}", headers=hs["maker"], json={"value": "900"})).status_code in (400, 422)               # no change
    try:
        ch = (await c.post(f"/sam/system/params/{KEY}", headers=hs["maker"], json={"value": "600"})).json()
        assert ch["status"] == "pending" and params.get(KEY) == 900                                                                 # nothing changes until a checker approves
        pend = {i["key"]: i for i in (await c.get("/sam/system/params", headers=hs["maker"])).json()["items"]}
        assert pend[KEY]["pending_change"] == ch["id"]
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["maker"], json={})).status_code == 403
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["checker"], json={})).json()["status"] == "applied"
        assert params.get(KEY) == 600
        assert {i["key"]: i for i in (await c.get("/sam/system/params", headers=hs["maker"])).json()["items"]}[KEY]["changed"] is True
        rb = await c.post(f"/sam/changes/{ch['id']}/rollback", headers=hs["checker"])
        assert rb.status_code == 200, rb.text
        assert params.get(KEY) == 900                                                                                               # back to the default
    finally:
        async with write_session() as s:
            await s.execute(delete(SystemParam).where(SystemParam.key == KEY))
            await s.execute(delete(ConfigChange).where(ConfigChange.object_key == KEY))
        params._VALUES.pop(KEY, None)


async def test_info_and_cache(app_client, hs):
    info = (await app_client.get("/sam/system/info", headers=hs["maker"])).json()
    assert info["version"] and info["migration"] and info["row_counts"].get("user", 0) > 0
    assert (await app_client.post("/sam/system/cache/clear", headers=hs["maker"])).json()["cleared"] == ["rights", "settings"]
    assert (await app_client.post("/sam/system/cache/clear", headers=hs["client"])).status_code == 403
