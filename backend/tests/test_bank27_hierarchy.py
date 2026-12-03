"""Phase 27: enterprise hierarchy (SPEC_BANK_ADMIN 3.4): tree, inherited settings with bounds, change preview and approval, close-down certificate, dormancy, CSV import."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.hierarchy import service as hs
from app.models.hierarchy import HierarchyNode
from app.models.identity import Company, User
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def M(app_client):
    return await login(app_client, None, "platform1", staff=True)


@pytest.fixture
async def C(app_client):
    return await login(app_client, None, "platform2", staff=True)


async def mk(c, h, name, type_, parent=None):
    r = await c.post("/sam/hierarchy/nodes", headers=h, json={"name": name, "type": type_, "parent_id": parent})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_override_rules_are_plain_and_correct():
    up = {"value": 100.0, "mode": "tighten", "bound": None, "stricter": "lower", "source_name": "Acme Holdings"}
    assert hs.check_override(up, 80) is None and hs.check_override(up, 100) is None
    assert "only lets you tighten" in hs.check_override(up, 150)
    assert "locked" in hs.check_override({**up, "mode": "locked"}, 50)
    lo = {**up, "mode": "loosen", "bound": 150.0}
    assert hs.check_override(lo, 150) is None and hs.check_override(lo, 120) is None and "up to 150" in hs.check_override(lo, 151)
    hi = {**up, "stricter": "higher", "mode": "tighten", "value": 5.0}  # for a "higher is stricter" key such as the number of approvers
    assert hs.check_override(hi, 6) is None and hs.check_override(hi, 4) is not None
    assert hs.check_override(None, 1e9) is None and hs.check_override({**up, "mode": "free"}, 1e9) is None


async def test_inheritance_shows_the_source_and_bounds_overrides(app_client, M):
    p = await mk(app_client, M, "Inherit Holdings", "parent")
    s1 = await mk(app_client, M, "Inherit Sub One", "subsidiary", p)
    loc = await mk(app_client, M, "Inherit Store 7", "location", s1)
    r = await app_client.put(f"/sam/hierarchy/nodes/{p}/settings", headers=M, json={"key": "limit.wire_daily", "value": 500000, "mode": "tighten", "stricter": "lower", "reason": "Group policy"})
    assert r.status_code == 200 and r.json()["source_name"] == "Inherit Holdings" and r.json()["own"] is True
    d = (await app_client.get(f"/sam/hierarchy/nodes/{loc}", headers=M)).json()
    s = next(x for x in d["settings"] if x["key"] == "limit.wire_daily")
    assert s["value"] == 500000 and s["source_name"] == "Inherit Holdings" and s["own"] is False  # a location inherits through the subsidiary
    assert [x["name"] for x in d["path"]] == ["Inherit Holdings", "Inherit Sub One", "Inherit Store 7"]
    # the subsidiary may tighten, not loosen
    assert (await app_client.put(f"/sam/hierarchy/nodes/{s1}/settings", headers=M, json={"key": "limit.wire_daily", "value": 250000})).status_code == 200
    bad = await app_client.put(f"/sam/hierarchy/nodes/{s1}/settings", headers=M, json={"key": "limit.wire_daily", "value": 900000})
    assert bad.status_code == 409 and "only lets you tighten" in bad.json()["error"]["message"]
    # the location now inherits the subsidiary's tighter value
    s = next(x for x in (await app_client.get(f"/sam/hierarchy/nodes/{loc}", headers=M)).json()["settings"] if x["key"] == "limit.wire_daily")
    assert s["value"] == 250000 and s["source_name"] == "Inherit Sub One"
    # locking the parent value is refused while a lower node already differs
    clash = await app_client.put(f"/sam/hierarchy/nodes/{p}/settings", headers=M, json={"key": "limit.wire_daily", "value": 500000, "mode": "locked"})
    assert clash.status_code == 409 and "outside this rule" in clash.json()["error"]["message"]
    # loosen up to a bound needs the bound
    assert (await app_client.put(f"/sam/hierarchy/nodes/{p}/settings", headers=M, json={"key": "limit.ach_daily", "value": 100, "mode": "loosen"})).status_code == 422
    assert (await app_client.put(f"/sam/hierarchy/nodes/{p}/settings", headers=M, json={"key": "limit.ach_daily", "value": 100, "mode": "loosen", "bound": 150})).status_code == 200
    assert (await app_client.put(f"/sam/hierarchy/nodes/{s1}/settings", headers=M, json={"key": "limit.ach_daily", "value": 140})).status_code == 200
    assert (await app_client.put(f"/sam/hierarchy/nodes/{loc}/settings", headers=M, json={"key": "limit.ach_daily", "value": 190})).status_code == 409


async def test_location_must_sit_under_a_subsidiary(app_client, M):
    p = await mk(app_client, M, "Loc Rule Holdings", "parent")
    r = await app_client.post("/sam/hierarchy/nodes", headers=M, json={"name": "Bad Store", "type": "location", "parent_id": p})
    assert r.status_code == 422 and "subsidiary" in r.json()["error"]["message"]


async def test_move_preview_shows_rights_changing_and_blocks_loops(app_client, M, C):
    a = await mk(app_client, M, "Move Group A", "parent")
    b = await mk(app_client, M, "Move Group B", "parent")
    sub = await mk(app_client, M, "Move Sub", "subsidiary", a)
    await app_client.put(f"/sam/hierarchy/nodes/{a}/settings", headers=M, json={"key": "limit.move_probe", "value": 10})
    await app_client.put(f"/sam/hierarchy/nodes/{b}/settings", headers=M, json={"key": "limit.move_probe", "value": 99})
    r = await app_client.post("/sam/hierarchy/changes", headers=M, json={"kind": "move", "node_id": sub, "target_parent_id": b})
    assert r.status_code == 200, r.text
    ch = r.json()
    assert {"key": "limit.move_probe", "from": 10, "to": 99} in ch["plan"]["settings_changing"]
    loop = await app_client.post("/sam/hierarchy/changes", headers=M, json={"kind": "move", "node_id": a, "target_parent_id": sub})
    assert loop.status_code == 409 and "under itself" in loop.json()["error"]["message"]
    assert (await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/approve", headers=M)).status_code == 403  # the maker cannot approve
    assert (await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/run", headers=C)).status_code == 409  # not approved yet
    assert (await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/approve", headers=C)).status_code == 200
    done = await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/run", headers=C)
    assert done.status_code == 200 and done.json()["status"] == "done"
    d = (await app_client.get(f"/sam/hierarchy/nodes/{sub}", headers=M)).json()
    assert d["path"][0]["name"] == "Move Group B"
    assert next(x for x in d["settings"] if x["key"] == "limit.move_probe")["value"] == 99


async def test_close_runs_cleanup_and_issues_a_certificate(app_client, M, C):
    async with write_session() as s:  # a throw-away company, so the shared test data is not closed
        co = Company(bank_id=(await s.scalar(select(Company.bank_id).limit(1))), name="Closing Test Co", short_code="CLSTST0001", segment="small_business", status="active")
        s.add(co)
        await s.flush()
        s.add(User(company_id=co.id, login_id="closeme1", display_name="Close Me", email="closeme1@example.test", status="active", user_type="client"))
        n = HierarchyNode(node_type="subsidiary", name="Closing Test Co", company_id=co.id)
        s.add(n)
        await s.flush()
        node_id, cid = n.id, co.id
    async with read_session() as s:
        before = (await hs.impact(s, node_id))["counts"]
    no_reason = await app_client.post("/sam/hierarchy/changes", headers=M, json={"kind": "close", "node_id": node_id})
    assert no_reason.status_code == 422
    ch = (await app_client.post("/sam/hierarchy/changes", headers=M, json={"kind": "close", "node_id": node_id, "reason": "Test closure"})).json()
    assert ch["plan"]["impact"]["counts"]["users"] == before["users"] and ch["status"] == "preview"
    await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/approve", headers=C)
    r = await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/run", headers=C)
    assert r.status_code == 200, r.text
    cert = r.json()["certificate"]
    assert cert["done"]["users_disabled"] == before["users"] and cert["hash"] and len(cert["hash"]) == 64
    async with read_session() as s:
        assert (await s.get(Company, cid)).status == "closed"
        assert (await s.scalar(select(User.id).where(User.company_id == cid, User.status == "active"))) is None
        after = (await hs.impact(s, node_id))["counts"]
        assert after["sessions"] == 0 and after["recurring_payments"] == 0 and after["future_payments"] == 0 and after["api_clients"] == 0
        assert (await s.get(HierarchyNode, node_id)).status == "closed"
    await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/run", headers=C)  # running again does nothing new
    assert (await app_client.post(f"/sam/hierarchy/changes/{ch['id']}/run", headers=C)).status_code == 409
    from app.core.errors import AppError

    async with read_session() as s:
        with pytest.raises(AppError, match="closed"):
            await hs.assert_can_pay(s, cid)


async def test_dormancy_blocks_new_payments_until_reactivated(app_client, M, C):
    async with write_session() as s:
        co = Company(bank_id=(await s.scalar(select(Company.bank_id).limit(1))), name="Sleepy Dormant Co", short_code="SLPDRM0001", segment="small_business", status="active")
        s.add(co)
        await s.flush()
        n = HierarchyNode(node_type="subsidiary", name="Sleepy Dormant Co", company_id=co.id)
        s.add(n)
        await s.flush()
        cid, nid = co.id, n.id
    async with write_session() as s:
        from app.core.audit import audit

        got = await hs.mark_dormant(s, None, days=180, now=utcnow() + timedelta(days=400))  # far in the future, so nothing is recent
        assert nid in got
    from app.core.errors import AppError

    async with read_session() as s:
        with pytest.raises(AppError, match="dormant"):
            await hs.assert_can_pay(s, cid)
    assert (await app_client.post(f"/sam/hierarchy/nodes/{nid}/reactivate", headers=C, json={"reason": "x"})).status_code == 422
    assert (await app_client.post(f"/sam/hierarchy/nodes/{nid}/reactivate", headers=C, json={"reason": "Client asked to resume"})).status_code == 200
    async with read_session() as s:
        await hs.assert_can_pay(s, cid)
    async with write_session() as s:  # the job marked every idle node in the shared data, not only this one: put them all back
        for n in (await s.scalars(select(HierarchyNode).where(HierarchyNode.status == "dormant"))).all():
            n.status = "active"


def test_csv_import_validation_is_plain():
    ok, probs = hs.parse_csv("name,type,parent\nTop,parent,\nEast,subsidiary,Top\nStore 1,location,East\n")
    assert len(ok) == 3 and probs == []
    _, probs = hs.parse_csv("name,type,parent\nTop,parent,\nTop,parent,\nX,widget,Top\nY,subsidiary,Nobody\nStore,location,Top\n")
    text = " ".join(probs)
    assert "appears twice" in text and "type must be" in text and "not in the file" in text and "belongs under a subsidiary" in text
    _, probs = hs.parse_csv("name,type,parent\nA,subsidiary,B\nB,subsidiary,A\n")
    assert any("loop" in p for p in probs)
    _, probs = hs.parse_csv("a,b\n1,2\n")
    assert probs == ["The file needs the columns: name, type, parent."]


async def test_import_preview_then_commit(app_client, M):
    csv_text = "name,type,parent\nImp Top,parent,\nImp East,subsidiary,Imp Top\nImp Store 1,location,Imp East\n"
    pre = await app_client.post("/sam/hierarchy/import", headers=M, json={"csv": csv_text})
    assert pre.status_code == 200 and pre.json()["created"] == 0 and pre.json()["rows"] == 3 and pre.json()["problems"] == []
    async with read_session() as s:
        assert (await s.scalar(select(HierarchyNode.id).where(HierarchyNode.name == "Imp Top"))) is None  # a preview writes nothing
    done = await app_client.post("/sam/hierarchy/import", headers=M, params={"commit": "true"}, json={"csv": csv_text})
    assert done.json()["created"] == 3
    tree = (await app_client.get("/sam/hierarchy/tree", headers=M)).json()["roots"]
    top = next(r for r in tree if r["name"] == "Imp Top")
    assert top["children"][0]["name"] == "Imp East" and top["children"][0]["children"][0]["type"] == "location"
    bad = await app_client.post("/sam/hierarchy/import", headers=M, params={"commit": "true"}, json={"csv": "name,type,parent\nA,subsidiary,B\n"})
    assert bad.json()["created"] == 0 and bad.json()["problems"]


async def test_hierarchy_needs_permission(app_client):
    assert (await app_client.get("/sam/hierarchy/tree")).status_code in (401, 403)
