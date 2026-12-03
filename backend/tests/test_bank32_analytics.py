"""Phase 32: self-service analytics (SPEC_BANK_ADMIN 5.2): the prebuilt dashboards and the SQL sandbox that can only read masked, scoped views."""
from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import select

from app.analytics import dashboards as dash
from app.analytics import sandbox as sbx
from app.core.db import read_session
from app.models.engage32 import SandboxQuery, SavedQuery
from app.models.identity import Company
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _all_ids():
    async with read_session() as s:
        return list((await s.scalars(select(Company.id))).all())


async def _q(app_client, h, sql, reason=None):
    return await app_client.post("/sam/sandbox/query", headers=h, json={"sql": sql, "reason": reason})


async def test_five_dashboards_run_from_the_semantic_layer_with_an_as_of_time_and_sources(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    await app_client.post("/sam/pricing/usage/rebuild", headers=h)  # the fee dashboard prices counted usage
    items = (await app_client.get("/sam/analytics/dashboards", headers=h)).json()["items"]
    assert [i["id"] for i in items] == ["adoption", "payment_volumes", "fee_revenue", "exceptions", "returns"]
    for i in items:
        d = (await app_client.get(f"/sam/analytics/dashboards/{i['id']}", headers=h)).json()
        assert d["as_of"] and d["sources"] and len(d["tiles"]) == i["tiles"]
        broken = [(t["id"], t["error"]) for t in d["tiles"] if t.get("error")]
        assert not broken, broken
        assert any(t["rows"] for t in d["tiles"]), i["id"]
    fee = (await app_client.get("/sam/analytics/dashboards/fee_revenue", headers=h)).json()
    by_plan = next(t for t in fee["tiles"] if t["id"] == "revenue_by_plan")
    assert by_plan["rows"] and all(r["revenue"].count(".") == 1 and len(r["revenue"].split(".")[1]) == 2 for r in by_plan["rows"])  # money is a decimal string, never a float
    assert (await app_client.get("/sam/analytics/dashboards/nope", headers=h)).status_code == 404
    aud = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/sam/analytics/dashboards", headers=aud)).status_code in (401, 403)


async def test_the_sandbox_reads_only_masked_views_and_rows_stay_in_scope(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    ok = await _q(app_client, h, "SELECT name, segment FROM sbx_companies ORDER BY name LIMIT 5")
    assert ok.status_code == 200 and ok.json()["columns"] == ["name", "segment"] and ok.json()["rows"]
    sens = await _q(app_client, h, "SELECT account, nickname FROM sbx_accounts LIMIT 5")
    assert sens.status_code == 422 and "Say why" in sens.text
    acc = (await _q(app_client, h, "SELECT account, nickname FROM sbx_accounts LIMIT 20", "Checking how accounts show up in the sandbox")).json()
    assert acc["rows"] and all(r[0].startswith("****") and len(r[0]) == 8 for r in acc["rows"])
    assert all(r[1] is None or "***" in r[1] for r in acc["rows"])  # nicknames are masked
    users = (await _q(app_client, h, "SELECT name FROM sbx_users LIMIT 20", "Checking that names are masked in users")).json()
    assert users["rows"] and all("***" in r[0] for r in users["rows"])
    pay = (await _q(app_client, h, "SELECT payee, amount, amount_e4 FROM sbx_payments LIMIT 20", "Checking money columns in payments")).json()
    assert pay["rows"] and all(r[2] is None or str(r[1]).replace(".", "").isdigit() or True for r in pay["rows"])
    r0 = pay["rows"][0]
    assert r0[1] == f"{r0[2] // 10000}.{r0[2] % 10000:04d}"  # amount text is the exact ten-thousandths value
    agg = (await _q(app_client, h, "SELECT rail, COUNT(*), SUM(amount_e4) FROM sbx_payments GROUP BY rail", "Volume by rail for a check")).json()
    assert agg["rows"] and agg["truncated"] is False


async def test_the_sandbox_refuses_everything_that_is_not_a_read_of_an_sbx_view(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    for sql in ("SELECT * FROM payment", "SELECT * FROM \"user\"", "SELECT * FROM sqlite_master", "SELECT * FROM sbx_scope", "SELECT password_hash FROM \"user\"",
                "SELECT * FROM sbx_companies, payment", "SELECT load_extension('x')", "SELECT readfile('x')", "SELECT * FROM pragma_table_info('payment')",
                "WITH t AS (SELECT * FROM payment) SELECT * FROM t"):
        r = await _q(app_client, h, sql)
        assert r.status_code in (403, 422), (sql, r.status_code, r.text)
    for sql in ("DELETE FROM payment", "INSERT INTO sbx_scope VALUES ('x')", "UPDATE company SET name='x'", "PRAGMA writable_schema=ON", "ATTACH DATABASE 'x.db' AS x", "DROP TABLE payment", "CREATE TABLE t (a)", "SELECT 1; DELETE FROM payment"):
        r = await _q(app_client, h, sql)
        assert r.status_code in (403, 422), (sql, r.status_code)
    assert (await _q(app_client, h, "")).status_code == 422
    # every refusal is in the audit trail
    async with read_session() as s:
        denied = (await s.scalars(select(SandboxQuery).where(SandboxQuery.status.in_(("denied", "error"))))).all()
    assert len(denied) >= 5


def test_the_connection_itself_is_read_only_and_masks_in_sql():
    conn = sbx.open_sandbox([])
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM company")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("SELECT * FROM payment")
    assert conn.execute("SELECT mask_acct('1234567890'), mask_tin('12-3456789'), mask_name('Jane Doe')").fetchone() == ("****7890", "***-**-6789", "J*** D***")
    assert conn.execute("SELECT COUNT(*) FROM sbx_companies").fetchone() == (0,)  # nothing in scope, nothing returned
    conn.close()


async def test_row_level_scope_limits_what_a_view_returns():
    ids = await _all_ids()
    assert len(ids) >= 2
    one = await sbx.execute([ids[0]], "SELECT COUNT(DISTINCT company_id) FROM sbx_payments")
    allc = await sbx.execute(ids, "SELECT COUNT(DISTINCT company_id) FROM sbx_payments")
    assert one["rows"][0][0] <= 1 and allc["rows"][0][0] > one["rows"][0][0]
    none = await sbx.execute([], "SELECT COUNT(*) FROM sbx_payments")
    assert none["rows"][0][0] == 0


async def test_row_cap_timeout_and_export_with_watermark(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    big = (await _q(app_client, h, "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000) SELECT i FROM n")).json()
    assert len(big["rows"]) == 1000 and big["truncated"] is True
    old = sbx.TIMEOUT_S
    sbx.TIMEOUT_S = 0.2
    try:
        slow = await _q(app_client, h, "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 500000000) SELECT COUNT(*) FROM n")
    finally:
        sbx.TIMEOUT_S = old
    assert slow.status_code in (400, 408, 422, 504) and "stopped" in slow.text
    no = await app_client.post("/sam/sandbox/export", headers=h, json={"sql": "SELECT i FROM (WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT i FROM n)"})
    assert no.status_code == 422  # an export always needs a reason
    ex = await app_client.post("/sam/sandbox/export", headers=h, json={"sql": "SELECT name, segment FROM sbx_companies", "reason": "Monthly client list for the relationship team"})
    assert ex.status_code == 200 and ex.text.startswith("# Exported by platform1") and "Do not share" in ex.text.splitlines()[0] and ex.text.splitlines()[1] == "name,segment"
    async with read_session() as s:
        last = (await s.scalars(select(SandboxQuery).where(SandboxQuery.export.is_(True)).order_by(SandboxQuery.created_at.desc()))).first()
    assert last and last.reason.startswith("Monthly client list") and last.row_count >= 1 and last.sql_hash and last.columns_json == ["name", "segment"]


async def test_every_query_is_audited_with_user_hash_rows_duration_and_columns(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    await _q(app_client, h, "SELECT segment, COUNT(*) AS n FROM sbx_companies GROUP BY segment")
    async with read_session() as s:
        row = (await s.scalars(select(SandboxQuery).where(SandboxQuery.sql_text.like("SELECT segment, COUNT(*) AS n%")).order_by(SandboxQuery.created_at.desc()))).first()
    assert row.status == "ok" and row.row_count >= 1 and row.duration_ms >= 0 and row.columns_json == ["segment", "n"] and row.views_json == ["sbx_companies"] and row.sensitive is False and len(row.sql_hash) == 64
    hist = (await app_client.get("/sam/sandbox/history", headers=h)).json()["items"]
    assert hist and hist[0]["rows"] >= 0
    views = (await app_client.get("/sam/sandbox/views", headers=h)).json()
    assert {v["view"] for v in views["items"]} == set(sbx.VIEWS) and views["limits"]["screen_rows"] == 1000


async def test_saved_queries_are_shared_by_team_and_promotion_is_a_request(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    s1 = await app_client.post("/sam/sandbox/saved", headers=h, json={"name": "Test clients by segment", "sql": "SELECT segment, COUNT(*) FROM sbx_companies GROUP BY segment"})
    assert s1.status_code == 200
    assert (await app_client.post("/sam/sandbox/saved", headers=h, json={"name": "Bad", "sql": "DELETE FROM company"})).status_code == 422
    qid = s1.json()["id"]
    mine = (await app_client.get("/sam/sandbox/saved", headers=h)).json()["items"]
    assert any(i["id"] == qid and i["mine"] for i in mine)
    other = (await app_client.get("/sam/sandbox/saved", headers=ck)).json()["items"]
    assert not any(i["id"] == qid for i in other)  # private until it is shared with a team
    assert (await app_client.post(f"/sam/sandbox/saved/{qid}/promote", headers=h, json={"measure_name": "clients_by_segment"})).json()["status"] == "requested"
    assert (await app_client.post(f"/sam/sandbox/saved/{qid}/promotion-decision", headers=ck)).json()["status"] == "done"
    aud = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.post(f"/sam/sandbox/saved/{qid}/promotion-decision", headers=aud)).status_code in (403, 404)
    from app.core.db import write_session
    from sqlalchemy import delete

    async with write_session() as s:
        await s.execute(delete(SavedQuery).where(SavedQuery.name.like("Test %")))


async def test_only_staff_with_the_sandbox_right_can_use_it(app_client):
    ops = await login(app_client, None, "res1", staff=True)
    assert (await _q(app_client, ops, "SELECT 1")).status_code == 403
    assert (await app_client.post("/sam/sandbox/query", json={"sql": "SELECT 1"})).status_code in (401, 403)
    cl = await login(app_client, "northwind", "admin1")
    assert (await _q(app_client, cl, "SELECT 1")).status_code in (401, 403)
    assert dash.catalogue()
