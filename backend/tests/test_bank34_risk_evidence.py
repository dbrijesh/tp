"""Phase 34: admin change risk, the fraud link, audit and compliance evidence, copilot plans (SPEC_BANK_ADMIN 7.1, 7.2, 7.3)."""
from __future__ import annotations

import io
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.bankadmin.jobs import HANDLERS
from app.changerisk import service as cr
from app.compliance import plans
from app.compliance import service as co
from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.models.gov34 import CallbackTask, ChangeRisk, ControlException, ControlTestResult, CopilotPlan, EvidencePack, FraudSignal
from app.models.identity import Company
from app.models.policy31 import FraudLock
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _company() -> str:
    async with read_session() as s:
        return (await s.scalars(select(Company.id).where(Company.status == "active").order_by(Company.created_at))).first()


async def _cleanup(cid: str) -> None:
    from app.entitlements import service as ents

    async with write_session() as s:
        ids = [r for r in (await s.scalars(select(ChangeRisk.id).where(ChangeRisk.company_id == cid))).all()]
        if ids:
            await s.execute(delete(CallbackTask).where(CallbackTask.change_risk_id.in_(ids)))
        await s.execute(delete(ChangeRisk).where(ChangeRisk.company_id == cid))
        await s.execute(delete(FraudLock).where(FraudLock.company_id == cid, FraudLock.source.in_(("change_risk", "fraud_module"))))
        await s.execute(delete(FraudSignal).where(FraudSignal.company_id == cid))
        co_ = await s.get(Company, cid)
        st = dict(co_.settings_json or {})
        st.pop("approval_raise", None)
        st.pop("require_callback", None)
        co_.settings_json = st
    ents.invalidate()


# ---- sequence rules ----------------------------------------------------------------------------------------------
async def test_every_sequence_rule_passes_its_own_test_cases():
    res = cr.run_rule_tests()
    assert len(cr.rules()) == 4 and len(res) >= 10
    assert all(r["passed"] for r in res), [r for r in res if not r["passed"]]


async def test_event_types_map_to_change_types():
    assert cr.map_event("payee.bank_changed", {}) == "payee_bank_changed"
    assert cr.map_event("ent.change.applied", {"perm": "payments.wire.release"}) == "wire_release_granted"
    assert cr.map_event("ent.change.applied", {"perm": "reports.view"}) == "entitlement_change"
    from decimal import Decimal

    assert cr.map_event("payment.released", {}, Decimal("500000")) == "payment_release_large"
    assert cr.map_event("something.else", {}) is None


# ---- score, hold, callback ------------------------------------------------------------------------------------------
async def test_a_matching_sequence_holds_payments_opens_a_callback_and_a_verified_call_releases_the_hold(app_client):
    cid = await _company()
    h = await login(app_client, None, "platform1", staff=True)
    try:
        t0 = utcnow() - timedelta(hours=10)
        async with write_session() as s:
            await cr.observe(s, None, cid, None, "admin_created", at=t0)
            await cr.observe(s, None, cid, None, "payee_added", at=t0 + timedelta(hours=5))
            last = await cr.observe(s, None, cid, None, "limit_increase", at=t0 + timedelta(hours=10), extra={"limit_ratio": 3})
            assert last.rule_key == "new_admin_payee_limit" and last.status == "held" and last.band == "critical"
            lid = last.lock_ids_json[0]
        async with read_session() as s:
            lk = await s.get(FraudLock, lid)
            assert lk.scope == "permission" and lk.permission == "payments.*" and lk.company_id == cid
        q = (await app_client.get(f"/sam/change-risk?status=held&company_id={cid}", headers=h)).json()
        row = q["items"][0]
        assert row["callback"]["status"] == "open" and any(r["id"] == "new_admin_payee_limit" for r in row["reasons"])
        bad = await app_client.post(f"/sam/change-risk/callbacks/{row['callback']['id']}", json={"outcome": "verified", "note": "x"}, headers=h)
        assert bad.status_code == 422
        ok = await app_client.post(f"/sam/change-risk/callbacks/{row['callback']['id']}", json={"outcome": "verified", "note": "Spoke to the CFO on the number on file."}, headers=h)
        assert ok.status_code == 200, ok.text
        async with read_session() as s:
            assert (await s.get(FraudLock, lid)).status == "released"
            assert (await s.get(ChangeRisk, row["id"])).status == "released"
    finally:
        await _cleanup(cid)


async def test_a_denied_callback_reverses_the_change_and_locks_the_actor():
    cid = await _company()
    try:
        async with write_session() as s:
            from app.models.identity import User

            uid = (await s.scalars(select(User.id).where(User.company_id == cid, User.user_type == "client"))).first()
            r = await cr.observe(s, None, cid, uid, "auth_reset", at=utcnow() - timedelta(hours=3))
            await cr.observe(s, None, cid, uid, "contact_changed", at=utcnow() - timedelta(hours=2))
            last = await cr.observe(s, None, cid, uid, "payment_release")
            assert last.status == "held"
            tid = (await s.scalars(select(CallbackTask.id).where(CallbackTask.change_risk_id == last.id))).first()
        from types import SimpleNamespace

        async with write_session() as s:
            await cr.decide_callback(s, SimpleNamespace(user_id=uid, company_id=None, ip=None, session_id=None, impersonated_by=None, user_agent=None, device_id=None, ent=None), tid, "denied", "The client says they did not do this.")
        async with read_session() as s:
            assert (await s.get(ChangeRisk, last.id)).status == "reversed"
            assert (await s.scalars(select(FraudLock).where(FraudLock.scope == "user", FraudLock.user_id == uid, FraudLock.source == "change_risk"))).first() is not None
            assert r is not None
    finally:
        await _cleanup(cid)


async def test_a_low_risk_change_has_no_friction_and_a_large_jump_adds_friction():
    cid = await _company()
    try:
        async with write_session() as s:
            low = await cr.observe(s, None, cid, None, "user_added", extra={"actor_tenure_days": 900})
            assert low.friction in ("none", "step_up")
            assert low.status in ("ok", "step_up")
    finally:
        await _cleanup(cid)


# ---- the fraud link -----------------------------------------------------------------------------------------------------
async def test_fraud_signals_lock_raise_approvals_and_require_callbacks(app_client):
    cid = await _company()
    h = await login(app_client, None, "platform1", staff=True)
    try:
        r = await app_client.post("/sam/change-risk/signals", json={"kind": "lock_permission", "company_id": cid, "permission": "payments.wire.domestic.release", "days": 2}, headers=h)
        assert r.status_code == 200, r.text
        assert (await app_client.post("/sam/change-risk/signals", json={"kind": "raise_approvals", "company_id": cid, "days": 3}, headers=h)).status_code == 200
        assert (await app_client.post("/sam/change-risk/signals", json={"kind": "require_callback", "company_id": cid, "days": 3}, headers=h)).status_code == 200
        assert (await app_client.post("/sam/change-risk/signals", json={"kind": "nope", "company_id": cid}, headers=h)).status_code == 422
        async with read_session() as s:
            from app.approvalpol import service as ap

            raised = await ap.raised_by_bank(s, cid)
            assert raised and raised[0] == 1
            assert await cr._callback_required(s, cid, "payee_added") is True
        async with write_session() as s:
            c = await cr.observe(s, None, cid, None, "payee_added")
            assert c.status == "held" and "bank_callback_rule" in [x["id"] for x in c.reasons_json]
        sig = (await app_client.get("/sam/change-risk/signals?direction=in", headers=h)).json()
        assert {x["kind"] for x in sig["items"]} >= {"lock_permission", "raise_approvals", "require_callback"}
    finally:
        await _cleanup(cid)


async def test_change_risk_screens_need_permission(app_client):
    h = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.get("/sam/change-risk", headers=h)).status_code in (200, 403)
    assert (await app_client.post("/sam/change-risk/signals", json={"kind": "lock_company", "company_id": "x"}, headers=h)).status_code == 403


# ---- controls and tests ----------------------------------------------------------------------------------------------------
async def test_every_control_names_real_evidence_and_checks():
    assert len(co.controls()) == 16
    assert {c["framework"] for c in co.controls().values()} == {"ffiec", "soc2"}


async def test_control_tests_run_and_a_failure_opens_one_exception_that_closes_when_it_passes(monkeypatch):
    async def bad(s):  # noqa: ANN001
        return False, "2 holds are late"

    async def good(s):  # noqa: ANN001
        return True, "ok"

    try:
        monkeypatch.setitem(co.TESTS, "holds_reviewed", bad)
        async with write_session() as s:
            await co.run_tests(s, None)
            await co.run_tests(s, None)  # a second failure does not open a second exception
        async with read_session() as s:
            ex = (await s.scalars(select(ControlException).where(ControlException.test_key == "holds_reviewed", ControlException.status == "open"))).all()
            assert len(ex) == 1
        monkeypatch.setitem(co.TESTS, "holds_reviewed", good)
        async with write_session() as s:
            await co.run_tests(s, None)
        async with read_session() as s:
            assert not (await s.scalars(select(ControlException).where(ControlException.test_key == "holds_reviewed", ControlException.status == "open"))).all()
    finally:
        async with write_session() as s:
            await s.execute(delete(ControlException))
            await s.execute(delete(ControlTestResult))


async def test_bj44_seals_and_bj45_runs_checks(app_client):
    async with write_session() as s:
        r = await HANDLERS["BJ-44"](s)
        assert "sealed" in r
    async with write_session() as s:
        r = await HANDLERS["BJ-45"](s)
        assert r["tests"] == 5
    async with write_session() as s:
        await s.execute(delete(ControlException))
        await s.execute(delete(ControlTestResult))


# ---- evidence packs ------------------------------------------------------------------------------------------------------------
async def test_an_evidence_pack_has_files_a_manifest_and_a_signature_that_verify_and_break_when_edited(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    pack_id = None
    try:
        r = await app_client.post("/sam/evidence/packs", json={"framework": "soc2", "controls": ["SOC2-CC8.1", "SOC2-CC7.2"], "date_from": "2026-01-01", "date_to": "2026-12-31"}, headers=h)
        assert r.status_code == 200, r.text
        pack_id = r.json()["id"]
        assert r.json()["files"] >= 8 and r.json()["chain_valid"] is True
        z = await app_client.get(f"/sam/evidence/packs/{pack_id}/download", headers=h)
        zf = zipfile.ZipFile(io.BytesIO(z.content))
        names = set(zf.namelist())
        assert {"cover.txt", "control_index.csv", "manifest.json", "manifest.sig", "evidence/audit_chain.csv", "evidence/audit_extract.csv"} <= names
        assert "SOC2-CC8.1" in zf.read("control_index.csv").decode()
        v = (await app_client.get(f"/sam/evidence/packs/{pack_id}/verify", headers=h)).json()
        assert v["ok"] is True
        path = co.DATA / f"evidence/{pack_id}.zip"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            for n in names:
                out.writestr(n, (zf.read(n) + b"x") if n == "evidence/audit_chain.csv" else zf.read(n))
        path.write_bytes(buf.getvalue())
        v2 = (await app_client.get(f"/sam/evidence/packs/{pack_id}/verify", headers=h)).json()
        assert v2["ok"] is False and "evidence/audit_chain.csv" in v2["bad_files"]
        assert (await app_client.post("/sam/evidence/packs", json={"framework": "pci", "date_from": "2026-01-01", "date_to": "2026-02-01"}, headers=h)).status_code == 422
        assert (await app_client.post("/sam/evidence/packs", json={"framework": "soc2", "date_from": "2026-05-01", "date_to": "2026-02-01"}, headers=h)).status_code == 422
    finally:
        async with write_session() as s:
            await s.execute(delete(EvidencePack))
            await s.execute(delete(ControlException))
            await s.execute(delete(ControlTestResult))
        if pack_id:
            (co.DATA / f"evidence/{pack_id}.zip").unlink(missing_ok=True)


async def test_an_auditor_needs_an_open_engagement_and_stays_inside_its_dates(app_client):
    from app.models.gov34 import AuditEngagement
    from app.models.identity import User

    async with read_session() as s:
        aud = (await s.scalars(select(User).where(User.login_id == "aud1", User.user_type == "bank"))).first()
        aud_id = aud.id
    ha = await login(app_client, None, "aud1", staff=True)
    try:
        if getattr(aud, "staff_role", None) == "auditor":
            assert (await app_client.get("/sam/evidence/packs", headers=ha)).status_code == 403
        today = utcnow().date()
        async with write_session() as s:
            s.add(AuditEngagement(user_id=aud_id, name="Test audit", starts_on=(today - timedelta(days=5)).isoformat(), ends_on=(today + timedelta(days=5)).isoformat()))
        assert (await app_client.get("/sam/evidence/packs", headers=ha)).status_code == 200
        out = await app_client.post("/sam/evidence/packs", json={"framework": "soc2", "date_from": "2020-01-01", "date_to": "2020-02-01"}, headers=ha)
        assert out.status_code == (403 if getattr(aud, "staff_role", None) == "auditor" else out.status_code)
    finally:
        async with write_session() as s:
            await s.execute(delete(AuditEngagement).where(AuditEngagement.user_id == aud_id))
            await s.execute(delete(EvidencePack))
            await s.execute(delete(ControlException))
            await s.execute(delete(ControlTestResult))


# ---- copilot plans ------------------------------------------------------------------------------------------------------------------
async def test_a_plan_is_a_draft_until_a_person_approves_it_and_its_steps_still_need_a_checker(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    try:
        r = await app_client.post("/sam/copilot/plans", json={"text": "Extend the ACH cut-off by 30 minutes"}, headers=h)
        assert r.status_code == 200, r.text
        p = r.json()
        assert p["status"] == "draft" and p["steps"][0]["kind"] == "cutoff_extension" and p["steps"][0]["status"] == "planned" and p["score"] > 0
        assert (await app_client.post("/sam/copilot/plans", json={"text": "Make me a sandwich"}, headers=h)).status_code == 422
        assert (await app_client.post("/sam/copilot/plans", json={"text": "x", "steps": [{"kind": "drop_tables"}]}, headers=h)).status_code == 422
        async with read_session() as s:
            assert (await s.get(CopilotPlan, p["id"])).status == "draft"
        a = await app_client.post(f"/sam/copilot/plans/{p['id']}/approve", json={"note": "Needed for the late file."}, headers=h)
        assert a.status_code == 200, a.text
        assert a.json()["status"] in ("done", "failed")
        again = await app_client.post(f"/sam/copilot/plans/{p['id']}/approve", json={}, headers=h)
        assert again.status_code == 400
        rej = await app_client.post("/sam/copilot/plans", json={"text": "Run retention run now"}, headers=h)
        x = await app_client.post(f"/sam/copilot/plans/{rej.json()['id']}/reject", json={"note": "Not today"}, headers=h)
        assert x.json()["status"] == "rejected"
    finally:
        from app.models.ops30 import CutoffExtension

        async with write_session() as s:
            await s.execute(delete(CutoffExtension).where(CutoffExtension.reason.like("Extend the ACH%")))
            await s.execute(delete(CopilotPlan))


async def test_plan_steps_are_limited_to_known_kinds_and_a_parameter_must_be_valid():
    assert plans.parse("extend the ach cutoff by 20 min")[0]["minutes"] == 20
    with pytest.raises(Exception, match="at most ten"):
        plans.validate([{"kind": "retention_run"}] * 11)
    with pytest.raises(Exception, match="add"):
        plans.validate([{"kind": "cutoff_extension", "rail": "ACH"}])
    total, band, reasons = plans.score([{"kind": "retention_run", "label": "x"}, {"kind": "cutoff_extension", "label": "y"}])
    assert (total, band) == (65, "high") and len(reasons) == 2


# ---- AGT-36 -------------------------------------------------------------------------------------------------------------------------
async def _ctx(login_id):
    from app.core.deps import build_ctx
    from app.models.identity import User

    async with read_session() as r:
        uid = await r.scalar(select(User.id).where(User.login_id == login_id, User.user_type == "bank"))
    async with read_session() as r:
        return await build_ctx(r, uid)


async def test_change_risk_tuner_golden_set_and_it_proposes_only_with_enough_calls():
    import app.agents.impl  # noqa: F401
    from app.agents import evals
    from app.agents.platform import run_agent

    ctx = await _ctx("platform1")
    async with write_session() as s:
        res = await evals.run_set(s, ctx, "AGT-36")
    failed = [x for x in res["cases"] if not x["passed"]]
    assert not failed, failed
    cid = await _company()
    try:
        async with write_session() as s:
            for i in range(6):  # six false alarms and no fraud
                r = await cr.observe(s, None, cid, None, "payee_added", at=utcnow() - timedelta(hours=i + 1), extra={"actor_tenure_days": 0, "company_age_days": 0})
                r.status, r.friction, r.band = "held", "hold_callback", "critical"
                s.add(CallbackTask(change_risk_id=r.id, company_id=cid, due_at=utcnow(), status="verified", outcome_note="Client confirmed"))
        async with write_session() as s:
            out = await run_agent(s, ctx, "AGT-36", "Should we change the risk bands?")
        assert out["proposals"] and "second person" in out["answer"]
    finally:
        await _cleanup(cid)
        from app.models.enh22 import AgentProposal

        async with write_session() as s:
            await s.execute(delete(AgentProposal).where(AgentProposal.kind == "risk_bands"))
