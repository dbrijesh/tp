"""FI-127 rules from PEP+, FI-128 ACH review items, FI-040/130 decisions, FI-136 final disposition and the full trail on one exception."""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.clock import clock
from app.core.db import read_session, write_session
from app.fileops import channels, pipeline, service
from app.models.accounts import Account
from app.models.fileops import RejectRecord
from app.models.ops import AchFilterRule, PPException
from tests.conftest import login

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
async def u(app_client):
    return {"pp": await login(app_client, "northwind", "pospay1")}


def _file(code: str, rows: list[tuple[str, str, str, str, str, str]], bad_total: bool = False) -> bytes:
    """rows = (key, account, value_date, amount in cents, status, description)."""
    today = clock.today().strftime("%Y%m%d")
    lines = [f"H{today}{code:<8}0001".ljust(80)]
    total = 0
    for key, acct, vd, cents, st, desc in rows:
        lines.append(f"D{key:<12}{acct:<12}{vd}{int(cents):015d}{st:<2}{desc:<30}".ljust(80))
        total += int(cents)
    lines.append(f"T{len(rows):08d}{total + (1 if bad_total else 0):015d}".ljust(80))
    return ("\n".join(lines) + "\n").encode()


async def _account(s) -> tuple[str, str]:
    from app.core import security
    nw = await _northwind_id()
    a = (await s.scalars(select(Account).where(Account.company_id == nw, Account.account_number_enc.is_not(None), Account.status == "open", Account.is_external.is_(False), Account.currency == "USD").order_by(Account.id).limit(1))).first()
    return a.id, security.decrypt(a.account_number_enc)


async def test_rules_made_in_pep_plus_appear_with_their_source_and_differences_are_listed(app_client):
    async with write_session() as s:
        aid, num = await _account(s)
        s.add(AchFilterRule(id="portalrule0001", company_id=(await s.get(Account, aid)).company_id, account_id=aid, mode="allow_listed", direction="debit", approval_status="approved", sync_status="Synced",
                            source="portal", originator_name="PORTAL ONLY"))
    data = _file("FI-127", [("PEPR-0001", num, "99991231", "500000", "AD", "1234567890" + "ACME UTILITIES".ljust(20))])
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-127", "ACHAUTH_FULL_1.dat", data, trigger="manual")
        assert run.status == "Completed", run.error
        assert run.params_json["rules"]["added"] == 1
        assert any(d["rule_id"] == "portalrule0001" and d["difference"] == "Missing in PEP+" for d in run.params_json["reconciliation"])   # a full file shows what PEP+ lacks
    async with read_session() as s:
        r = await s.scalar(select(AchFilterRule).where(AchFilterRule.rule_ref == "PEPR-0001"))
        assert r.source == "PEP+" and r.max_amount == Decimal("5000") and r.originator_name == "ACME UTILITIES"
    # a delta carries a change and a delete; it does not report differences
    delta = _file("FI-127", [("PEPR-0001", num, "99991231", "700000", "CH", "1234567890" + "ACME UTILITIES".ljust(20)), ("PEPR-0001", num, "99991231", "0", "DL", "")])
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-127", "ACHAUTH_DELTA_2.dat", delta, trigger="manual")
        assert run.status == "Completed" and run.params_json["rules"] == {"added": 0, "changed": 1, "removed": 1} and run.params_json["reconciliation"] == []
    async with read_session() as s:
        r = await s.scalar(select(AchFilterRule).where(AchFilterRule.rule_ref == "PEPR-0001"))
        assert r.sync_status == "Removed in PEP+" and r.expires_at < clock.today().isoformat()


async def test_review_item_decision_goes_out_and_final_disposition_completes_the_trail(app_client, u):
    c = app_client
    async with write_session() as s:
        aid, num = await _account(s)
    ref = f"PEPE{clock.today():%m%d}9001"
    data = _file("FI-128", [(ref, num, clock.today().strftime("%Y%m%d"), "125000", "DB", "9876543210" + "SAMPLE UTILITY".ljust(17) + "CCD")])
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-128", "ACHREVPOST_1.dat", data, trigger="manual")
        assert run.status == "Completed", run.error
    async with read_session() as s:
        e = await s.scalar(select(PPException).where(PPException.ach_entry_ref == ref))
        assert e.kind == "ach" and e.status == "open" and e.decision_cutoff_at is not None and e.trail_json[0]["step"] == "Received from PEP+"
        eid = e.id
    # the Fraud Center "ACH review" tab lists it; the other tab does not
    h = u["pp"]
    rv = (await c.get("/pp-exceptions", headers=h, params={"review": "true", "status": "open"})).json()
    assert eid in [x["id"] for x in rv["items"]]
    assert eid not in [x["id"] for x in (await c.get("/pp-exceptions", headers=h, params={"review": "false", "status": "open"})).json()["items"]]
    bad = await c.post("/pp-exceptions/decide", headers=h, json={"items": [{"id": eid, "decision": "return", "reason": "Does not match"}]})
    assert bad.status_code == 200 and bad.json()["failed"] and "Nacha return code" in str(bad.json()["failed"])             # review returns need an R code
    ok = await c.post("/pp-exceptions/decide", headers=h, json={"items": [{"id": eid, "decision": "return", "reason": "R10"}]})
    assert ok.status_code == 200 and ok.json()["done"] and not ok.json()["failed"], ok.text
    async with write_session() as s:
        run = await service.run_outbound(s, "FI-040", trigger="manual")
        assert run.status == "Completed" and run.counts_json["loaded"] >= 1
        run2 = await service.run_outbound(s, "FI-130", trigger="manual")                                                  # review items never go on the authorization-exception file
        assert run2.counts_json["loaded"] == 0
    # the bank's final word; one that disagrees is queued for a person
    fin = _file("FI-136", [(ref, num, clock.today().strftime("%Y%m%d"), "125000", "PD", "Paid by bank")])
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-136", "PPFINDISP_1.dat", fin, trigger="manual")
        assert run.status == "Completed" and run.counts_json["mismatched"] == 1, run.error
    async with read_session() as s:
        e = await s.get(PPException, eid)
        steps = [t["step"] for t in e.trail_json]
        assert steps == ["Received from PEP+", "Decision made", "Decision sent", "Final disposition"], steps
        assert e.final_status == "paid" and e.status == "returned"
        assert await s.scalar(select(RejectRecord.id).where(RejectRecord.interface_code == "FI-136", RejectRecord.error.like("We sent returned but the bank finished it as paid%")))
    shown = (await c.get("/pp-exceptions", headers=h, params={"status": "returned", "review": "true"})).json()["items"]
    assert next(x for x in shown if x["id"] == eid)["final_status"] == "paid"


async def _northwind_id() -> str:
    from sqlalchemy import func
    from app.models.identity import Company
    async with read_session() as s:
        return (await s.scalar(select(Company.id).where(func.lower(Company.short_code) == "northwind")))


async def test_unknown_final_disposition_item_is_rejected_and_pipes_stay_green(app_client):
    async with write_session() as s:
        aid, num = await _account(s)
    fin = _file("FI-136", [("NOSUCHITEM", num, clock.today().strftime("%Y%m%d"), "100", "PD", "x")])
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-136", "PPFINDISP_2.dat", fin, trigger="manual")
        assert run.counts_json["rejected"] == 1
    _ = channels


async def test_check_exception_shows_the_whole_trail_from_ppexc02_to_final_disposition(app_client, u):
    """Exit check: PPEXC02 -> decision -> ISO2 -> PPDEC02 -> FI-136 on one exception."""
    c = app_client
    async with write_session() as s:
        aid, num = await _account(s)
    chk = "88" + clock.today().strftime("%m%d") + "77"
    today = clock.today().strftime("%Y%m%d")
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-067", "PPEXC02_1.dat", _file("FI-067", [(chk, num, today, "432100", "OK", "ACME SUPPLIES")]), trigger="manual")
        assert run.status in ("Completed", "Completed with rejects"), run.error
    async with read_session() as s:
        e = await s.scalar(select(PPException).where(PPException.check_number == chk))
        eid = e.id
    assert (await c.post("/pp-exceptions/decide", headers=u["pp"], json={"items": [{"id": eid, "decision": "pay"}]})).json()["done"]
    async with write_session() as s:
        run = await service.run_outbound(s, "FI-068", trigger="manual")                                                       # ISO2
        assert run.status == "Completed"
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-069", "PPDEC02_1.dat", _file("FI-069", [(chk, num, today, "432100", "OK", "Paid")]), trigger="manual")
        assert run.status in ("Completed", "Completed with rejects"), run.error
    async with write_session() as s:
        run = await pipeline.process_file(s, "FI-136", "PPFINDISP_3.dat", _file("FI-136", [(chk, num, today, "432100", "PD", "Paid by bank")]), trigger="manual")
        assert run.status == "Completed" and run.counts_json["mismatched"] == 0, run.error                                   # agrees with what we sent: no ops item
    async with read_session() as s:
        e = await s.get(PPException, eid)
        assert [t["step"] for t in e.trail_json] == ["Received from SMS/ARP", "Decision made", "Decision sent", "Host recorded decision", "Final disposition"], e.trail_json
        assert [t["ref"] for t in e.trail_json][0] == "PPEXC02" and e.trail_json[2]["ref"] == "ISO2" and e.final_status == "paid"
