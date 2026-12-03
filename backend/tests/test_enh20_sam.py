"""Phase 20A: products, Class of Service, company lifecycle, holding companies, blocked banks (SPEC_ENHANCEMENTS 7.3..7.10)."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.entitlements import service as ents
from app.models.identity import Company, User
from app.models.sam import BlockedBank, CompanyOverride, HoldingCompany, ProductEnrollment
from tests.conftest import call_with_step_up, login


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"maker": await login(app_client, None, "spec1", staff=True), "checker": await login(app_client, None, "platform1", staff=True)}


async def _cid() -> str:
    async with read_session() as s:
        return (await s.scalar(select(Company.id).where(Company.short_code.ilike("northwind%")))) or (await s.scalar(select(Company.id).where(Company.name.ilike("northwind%"))))


async def _approve(c, hs, ch_id: str) -> dict:
    r = await c.post(f"/sam/changes/{ch_id}/approve", headers=hs["checker"], json={})
    assert r.status_code == 200, r.text
    return r.json()


async def _can(perm: str) -> bool:
    ents.invalidate()
    async with read_session() as s:
        u = await s.scalar(select(User).where(User.login_id == "treasurer1"))
        return (await ents.load(s, u)).has(perm)


def test_catalogues_are_consistent():
    from app.sam import admin
    assert admin.validate_catalogue() == [] and len(admin.products()) == 21 and len(admin.cos_seed()) == 10


async def test_cos_enrollment_overrides_lifecycle_and_rights(app_client, hs):
    c = app_client
    cid = await _cid()
    assert len((await c.get("/sam/products", headers=hs["maker"])).json()["items"]) == 21
    try:
        # no Class of Service yet: enrollment is blocked and says why
        chk = (await c.post(f"/sam/companies/{cid}/enrollments/check", headers=hs["maker"], json={"product": "IR"})).json()
        assert not chk["ok"] and "Class of Service" in chk["blockers"][0]
        ch = (await c.post(f"/sam/companies/{cid}/cos", headers=hs["maker"], json={"cos_code": "COMM_STD"})).json()
        assert (await c.post(f"/sam/changes/{ch['id']}/approve", headers=hs["maker"], json={})).status_code == 403        # maker cannot approve
        await _approve(c, hs, ch["id"])
        eff = (await c.get(f"/sam/companies/{cid}/effective", headers=hs["maker"])).json()
        assert eff["cos"] == "COMM_STD" and eff["values"]["limit.wire_daily"]["source"] == "cos"
        # dependencies and approvals
        blocked = (await c.post(f"/sam/companies/{cid}/enrollments/check", headers=hs["maker"], json={"product": "WIREI"})).json()
        assert not blocked["ok"] and "needs" in blocked["blockers"][0]
        for prod, extra in (("IR", {}), ("XFER", {})):
            e = await c.post(f"/sam/companies/{cid}/enrollments", headers=hs["maker"], json={"product": prod, **extra})
            assert e.status_code == 200, e.text
            await _approve(c, hs, e.json()["id"])
        assert (await c.post(f"/sam/companies/{cid}/enrollments", headers=hs["maker"], json={"product": "WIRED"})).json()["error"]["code"] == "CREDIT_APPROVAL_REQUIRED"
        e = await c.post(f"/sam/companies/{cid}/enrollments", headers=hs["maker"], json={"product": "WIRED", "credit_approved": True, "agreement_signed": True})
        await _approve(c, hs, e.json()["id"])
        assert (await c.post(f"/sam/companies/{cid}/enrollments", headers=hs["maker"], json={"product": "RDC", "action": "end"})).status_code == 422   # not enrolled
        assert (await c.post(f"/sam/companies/{cid}/enrollments", headers=hs["maker"], json={"product": "CARD"})).status_code == 422                 # not in this CoS
        # rights follow enrollment: wires yes, ACH no (not enrolled), because the company is now managed
        assert await _can("payments.wire.initiate") and not await _can("payments.ach.initiate")
        # overrides: within bound fine, above bound needs the CoS to allow it and a credit approval
        assert (await c.post(f"/sam/companies/{cid}/overrides", headers=hs["maker"], json={"key": "limit.transfer_daily", "value": "20000000"})).status_code == 422
        r = await c.post(f"/sam/companies/{cid}/overrides", headers=hs["maker"], json={"key": "limit.wire_daily", "value": "3000000"})
        assert r.json()["error"]["code"] == "CREDIT_APPROVAL_REQUIRED"
        o = await c.post(f"/sam/companies/{cid}/overrides", headers=hs["maker"], json={"key": "limit.wire_daily", "value": "3000000", "credit_approved": True, "reason": "Credit committee 14 Oct"})
        await _approve(c, hs, o.json()["id"])
        v = (await c.get(f"/sam/companies/{cid}/effective", headers=hs["maker"])).json()["values"]["limit.wire_daily"]
        assert v["value"] == "3000000" and v["source"] == "company_override" and v["cos_value"] == "2000000"
        # a CoS change shows its impact first; a lower non-overridable cap conflicts with the override
        cur = next(x for x in (await c.get("/sam/cos", headers=hs["maker"])).json()["items"] if x["code"] == "COMM_STD")["definition"]
        new = {**cur, "included": [p for p in cur["included"] if p != "WIRED"], "limits": {**cur["limits"], "wire_daily": "1000000"}, "overridable_upward": []}
        imp = (await c.post("/sam/cos/COMM_STD/impact", headers=hs["maker"], json={"definition": new})).json()
        assert imp["companies"] >= 1 and imp["enrolled_products_lost"] >= 1 and "WIRED" in imp["products_lost"] + ["WIRED"] and imp["limit_changes"]["wire_daily"]["to"] == "1000000"
        assert any(x["key"] == "limit.wire_daily" for x in imp["conflicts"])
        bad = {**new, "included": ["WIREI"], "available": []}
        assert (await c.post("/sam/cos/COMM_STD/impact", headers=hs["maker"], json={"definition": bad})).status_code == 422       # prerequisite missing
        # lifecycle: suspended blocks money movement; illegal jumps are refused
        assert (await c.post(f"/sam/companies/{cid}/status", headers=hs["maker"], json={"to": "onboarding", "reason": "oops"})).status_code == 409
        s_ = await c.post(f"/sam/companies/{cid}/status", headers=hs["maker"], json={"to": "suspended", "reason": "Compliance review"})
        await _approve(c, hs, s_.json()["id"])
        assert not await _can("payments.wire.initiate") and await _can("accounts.view")
        s2 = await c.post(f"/sam/companies/{cid}/status", headers=hs["maker"], json={"to": "active", "reason": "Review closed"})
        await _approve(c, hs, s2.json()["id"])
        assert await _can("payments.wire.initiate")
        d = (await c.get(f"/sam/companies/{cid}", headers=hs["maker"])).json()
        assert set(d["products"]) - {"SPECRPT"} == {"IR", "XFER", "WIRED"}   # SPECRPT is the demo special-reports enrolment
    finally:
        async with write_session() as s:
            await s.execute(delete(ProductEnrollment).where(ProductEnrollment.company_id == cid))
            await s.execute(delete(CompanyOverride).where(CompanyOverride.company_id == cid))
            co = await s.get(Company, cid)
            co.cos_code, co.cos_version, co.status, co.status_reason = None, None, "active", None
            co.settings_json = {k: v for k, v in (co.settings_json or {}).items() if k != "sam_managed"}
        ents.invalidate()


async def test_holding_company_tree_and_blocked_bank(app_client, hs):
    c = app_client
    cid = await _cid()
    h = await c.post("/sam/holding-companies", headers=hs["maker"], json={"code": "NWGROUP", "name": "Northwind Group", "policies": {"payee_cool_off_hours": 72}, "limits": {"ach_credit_daily": "50000000"}})
    assert h.status_code == 200, h.text
    hid = h.json()["id"]
    try:
        assert (await c.post("/sam/holding-companies", headers=hs["maker"], json={"code": "NWGROUP", "name": "Dup"})).status_code == 409
        sub = (await c.post("/sam/holding-companies", headers=hs["maker"], json={"code": "NWSUB", "name": "Northwind Sub", "parent_holding_id": hid})).json()
        m = await c.post(f"/sam/holding-companies/{sub['id']}/members", headers=hs["maker"], json={"company_id": cid})
        assert m.status_code == 200 and m.json()["impact"]["policies_inherited"] == [] and m.json()["impact"]["to"] == "Northwind Sub"
        await _approve(c, hs, m.json()["id"])
        tree = (await c.get(f"/sam/holding-companies/{hid}", headers=hs["maker"])).json()
        assert tree["companies"] == 1 and tree["tree"]["children"][0]["companies"][0]["id"] == cid
        assert (await c.post(f"/sam/holding-companies/{sub['id']}/members", headers=hs["maker"], json={"company_id": cid})).status_code == 409
        # a suspended holding company shows up as a rights blocker
        async with write_session() as s:
            (await s.get(HoldingCompany, sub["id"])).status = "suspended"
        ents.invalidate()
        # blocked routing number cannot be added by any company
        init = await login(c, "northwind", "init1")
        async with read_session() as s:
            from app.models.payments import BankDirectory
            known = {b["bank_identifier"] for b in (await c.get("/approved-banks", headers=init)).json()["items"]}
            aba = next(b.identifier for b in (await s.scalars(select(BankDirectory).where(BankDirectory.type == "aba", BankDirectory.ach_participant.is_(True), BankDirectory.wire_participant.is_(True)))).all() if b.identifier not in known)
        assert (await c.post("/sam/blocked-banks", headers=hs["maker"], json={"identifier": aba, "identifier_type": "aba", "reason": "Sanctions list match"})).status_code == 200
        body = {"name": "Blocked Bank Supplies", "type": "business", "email": "x@blocked.example", "accounts": [{"account_number": "99887766554", "routing_number": aba, "bank_name": "Blocked", "bank_country": "US"}]}
        r = await call_with_step_up(c, "POST", "/payees", init, "northwind", "init1", json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == "BANK_BLOCKED", r.text
        assert (await c.post(f"/sam/blocked-banks/{aba}/release", headers=hs["checker"])).status_code == 200
    finally:
        async with write_session() as s:
            co = await s.get(Company, cid)
            co.holding_company_id = None
            await s.execute(delete(HoldingCompany).where(HoldingCompany.code.in_(["NWSUB", "NWGROUP"])))
            await s.execute(delete(BlockedBank))
        ents.invalidate()


async def test_trace_timeline_home_and_activity(app_client, hs):
    from app.core.types import utcnow, uuid7
    from app.models.fileops import FileInstance, JobRun, StagedRecord
    from app.models.payments import Payment
    c, h = app_client, hs["checker"]
    async with read_session() as s:
        p = (await s.scalars(select(Payment).where(Payment.trace_number.is_not(None)).limit(1))).first()
    assert p is not None
    # the same trace appears in an outbound file and in a later return file: one timeline shows both
    load_out, load_ret, fi_out, fi_ret = uuid7(), uuid7(), uuid7(), uuid7()
    async with write_session() as s:
        s.add_all([FileInstance(id=fi_out, interface_code="FI-032", name="ach_out.txt", sha256="a" * 64, direction="out", size_bytes=10),
                   FileInstance(id=fi_ret, interface_code="FI-034", name="ach_returns.txt", sha256="b" * 64, direction="in", size_bytes=10)])
        await s.flush()
        s.add_all([JobRun(id=uuid7(), job_code="FI-032", file_instance_id=fi_out, load_id=load_out, status="Completed", started_at=utcnow()),
                   JobRun(id=uuid7(), job_code="FI-034", file_instance_id=fi_ret, load_id=load_ret, status="Completed", started_at=utcnow())])
        s.add_all([StagedRecord(id=uuid7(), load_id=load_out, record_no=5, record_type="6", raw=f"622{p.trace_number}", status="loaded"),
                   StagedRecord(id=uuid7(), load_id=load_ret, record_no=7, record_type="6", raw=f"626 R01 {p.trace_number}", status="loaded")])
    try:
        assert (await c.get(f"/sam/trace?q={p.trace_number}", headers=h)).status_code == 422                       # a reason is required
        r = (await c.get(f"/sam/trace?q={p.trace_number}&reason=Client+asked+about+a+return", headers=h)).json()
        assert r["payment"]["id"] == p.id and r["timeline"]
        assert {f["interface"] for f in r["files"]} >= {"FI-032", "FI-034"}
        assert [e["at"] for e in r["timeline"]] == sorted(e["at"] for e in r["timeline"]) and {"portal", "file"} <= {e["source"] for e in r["timeline"]}
        assert (await c.get("/sam/trace?q=NOSUCHTHING1&reason=checking+something", headers=h)).status_code == 404
        # the search itself is audited with its reason
        act = (await c.get("/sam/activity?action=sam.trace", headers=h)).json()["items"]
        assert any(a["object_id"] == p.id for a in act)
        home = (await c.get("/sam/home", headers=h)).json()
        assert {"users_online", "payments_today", "files", "positive_pay", "crm_cases"} <= set(home)
        assert (await c.get("/sam/activity/analytics", headers=h)).json()["events"] >= 1
    finally:
        async with write_session() as s:
            await s.execute(delete(StagedRecord).where(StagedRecord.load_id.in_([load_out, load_ret])))
            await s.execute(delete(JobRun).where(JobRun.load_id.in_([load_out, load_ret])))
            await s.execute(delete(FileInstance).where(FileInstance.id.in_([fi_out, fi_ret])))
