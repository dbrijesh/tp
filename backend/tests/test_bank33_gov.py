"""Phase 33: configuration governance, feature flags, parameters, data classes, retention, legal hold and privacy requests (SPEC_BANK_ADMIN 6.3, 6.5)."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.bankadmin.jobs import HANDLERS
from app.core.db import read_session, write_session
from app.core.types import utcnow
from app.flags import service as fl
from app.models.fileops import LegalHold
from app.models.gov33 import FlagState, RetentionHold, RetentionRun
from app.models.identity import Company, User
from app.retention import classes as dc
from app.retention import service as rt
from tests.conftest import login

pytestmark = pytest.mark.asyncio


# ---- data classes ----------------------------------------------------------------------------------------------
async def test_every_table_and_event_family_has_a_data_class_and_the_startup_check_fails_without_one(monkeypatch):
    assert dc.unclassified() == {"tables": [], "events": []}
    assert dc.classify("payment") == "payment_record" and dc.classify("sandbox_query") == "sandbox_query_log" and dc.classify("retention_run") == "legal_hold_record"
    dc.check()
    real = dc.classify
    monkeypatch.setattr(dc, "classify", lambda t: None if t == "payee" else real(t))
    with pytest.raises(RuntimeError, match="payee"):
        dc.check()


# ---- flags -----------------------------------------------------------------------------------------------------
def _d(**kw):
    return {"key": "t_flag", "type": "boolean", "default": False, "rules": [], "stages": [], **kw}


async def test_flag_targeting_percentage_and_kill_switch_logic():
    nw = {"company_id": "c1", "segment": "corporate", "tier": "gold", "pilot": ["early_access"], "institution": "main", "role": None}
    assert fl.decide(_d(rules=[{"when": {"segment": ["corporate"]}}]), False, -1, nw) is True
    assert fl.decide(_d(rules=[{"when": {"segment": ["small_business"]}}]), False, -1, nw) is False
    assert fl.decide(_d(rules=[{"when": {"pilot": ["early_access"]}}]), False, -1, nw) is True
    assert fl.decide(_d(default=True), True, -1, nw) is False  # a killed boolean flag is off for everyone
    ids = [f"company-{i}" for i in range(400)]
    on = [i for i in ids if fl.decide(_d(rules=[{"percent": 25}]), False, -1, {"company_id": i})]
    assert 60 < len(on) < 140  # about a quarter
    assert on == [i for i in ids if fl.decide(_d(rules=[{"percent": 25}]), False, -1, {"company_id": i})]  # stable
    grown = [i for i in ids if fl.decide(_d(rules=[{"percent": 50}]), False, -1, {"company_id": i})]
    assert set(on) <= set(grown)  # a company in at 25% stays in at 50%
    st = [{"name": "Pilot", "when": {"pilot": ["early_access"]}}, {"name": "Half", "percent": 50}]
    assert fl.decide(_d(stages=st), False, 0, {"company_id": "x", "pilot": []}) is False
    assert fl.decide(_d(stages=st), False, 0, nw) is True
    assert fl.decide(_d(stages=st), False, 2, {"company_id": "x"}) is True  # past the last stage means everyone


async def test_flag_definitions_need_an_owner_and_an_expiry_and_go_through_a_checker(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    bad = await app_client.post("/sam/flags", headers=mk, json={"definition": {"key": "no_owner", "expires_on": "2027-01-01"}})
    assert bad.status_code == 422 and "owner" in bad.text
    assert (await app_client.post("/sam/flags", headers=mk, json={"definition": {"key": "no_expiry", "owner": "Me"}})).status_code == 422
    assert (await app_client.post("/sam/flags", headers=mk, json={"definition": {"key": "bad_target", "owner": "Me", "expires_on": "2027-01-01", "rules": [{"when": {"colour": ["red"]}}]}})).status_code == 422
    r = await app_client.post("/sam/flags", headers=mk, json={"definition": {"key": "gov_test_flag", "owner": "QA", "expires_on": "2027-12-31", "description": "Test", "default": False, "rules": [{"when": {"segment": ["corporate"]}}]}})
    assert r.status_code == 200
    n = r.json()["version"]
    assert (await app_client.post(f"/sam/flags/gov_test_flag/versions/{n}/submit", headers=mk)).json()["state"] == "in_review"
    assert (await app_client.post(f"/sam/flags/gov_test_flag/versions/{n}/approve", headers=mk)).status_code == 403  # the maker cannot approve
    assert (await app_client.post(f"/sam/flags/gov_test_flag/versions/{n}/approve", headers=ck)).json()["state"] == "approved"
    assert (await app_client.post(f"/sam/flags/gov_test_flag/versions/{n}/activate", headers=ck)).json()["state"] == "active"
    items = {f["key"]: f for f in (await app_client.get("/sam/flags", headers=mk)).json()["items"]}
    assert items["gov_test_flag"]["rules"] and not items["gov_test_flag"]["seed"] and items["new_cash_studio_layout"]["seed"]
    me = (await app_client.get("/flags/evaluate", headers=await login(app_client, "northwind", "viewer1"))).json()["flags"]
    assert me["gov_test_flag"] is True and me["instant_payments_banner"] is True  # Northwind is corporate; the second flag defaults to on
    assert (await app_client.get("/flags/evaluate")).status_code == 401


async def test_kill_switch_needs_no_checker_but_a_reason_and_is_audited(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    assert (await app_client.post("/sam/flags/instant_payments_banner/kill", headers=h, json={"reason": ""})).status_code == 422
    assert (await app_client.post("/sam/flags/nope/kill", headers=h, json={"reason": "testing it"})).status_code == 404
    assert (await app_client.post("/sam/flags/instant_payments_banner/kill", headers=h, json={"reason": "Banner shows the wrong cut-off"})).json()["killed"] is True
    cl = await login(app_client, "northwind", "viewer1")
    assert (await app_client.get("/flags/evaluate", headers=cl)).json()["flags"]["instant_payments_banner"] is False
    ev = (await app_client.get("/sam/flags/events?key=instant_payments_banner", headers=h)).json()["items"]
    assert ev[0]["action"] == "kill" and ev[0]["reason"].startswith("Banner")
    assert (await app_client.post("/sam/flags/instant_payments_banner/restore", headers=h, json={"reason": "Fixed"})).json()["killed"] is False
    fl.refresh()
    async with read_session() as s:
        from app.models.platform import AuditEvent as AE
        assert (await s.scalar(select(AE).where(AE.action == "flag.killed").order_by(AE.seq.desc()))) is not None


async def test_staged_rollout_moves_on_after_its_hold_and_pauses_when_health_is_bad(app_client, monkeypatch):
    h = await login(app_client, None, "platform1", staff=True)
    assert (await app_client.post("/sam/flags/instant_payments_banner/rollout/start", headers=h, json={})).status_code == 422  # no stages
    assert (await app_client.post("/sam/flags/new_cash_studio_layout/rollout/start", headers=h, json={})).json()["stage"] == 0
    assert (await app_client.post("/sam/flags/rollouts/advance", headers=h)).json()["moved"] == []  # the hold has not passed
    async with write_session() as s:
        st = await s.scalar(select(FlagState).where(FlagState.key == "new_cash_studio_layout"))
        st.stage_since = utcnow() - timedelta(hours=25)

    async def calm(s):  # noqa: ANN001
        return 0.0
    monkeypatch.setitem(fl.MEASURES, "failed_signins_1h", calm)
    assert (await app_client.post("/sam/flags/rollouts/advance", headers=h)).json()["moved"] == ["new_cash_studio_layout"]
    async with write_session() as s:
        st = await s.scalar(select(FlagState).where(FlagState.key == "new_cash_studio_layout"))
        assert st.stage == 1
        st.stage_since = utcnow() - timedelta(hours=49)

    async def bad(s):  # noqa: ANN001
        return 99.0
    monkeypatch.setitem(fl.MEASURES, "failed_signins_1h", bad)
    r = (await app_client.post("/sam/flags/rollouts/advance", headers=h)).json()
    assert r["paused"] == ["new_cash_studio_layout"] and r["moved"] == []
    ev = (await app_client.get("/sam/flags/events?key=new_cash_studio_layout", headers=h)).json()["items"]
    assert ev[0]["action"] == "auto_pause" and "failed_signins_1h was 99" in ev[0]["reason"]
    cal = (await app_client.get("/sam/governance/calendar", headers=h)).json()["items"]
    assert not any("new_cash_studio_layout" in c["what"] for c in cal)  # a paused rollout has nothing scheduled
    async with write_session() as s:
        await s.execute(delete(FlagState).where(FlagState.key == "new_cash_studio_layout"))
    fl.refresh()


async def test_stale_flags_are_listed_and_bj42_writes_the_counts():
    async with write_session() as s:
        stale = {x["key"]: x for x in await fl.stale(s)}
    assert "legacy_report_builder" in stale and any("Expired" in w for w in stale["legacy_report_builder"]["why"])
    async with write_session() as s:
        await fl.is_on(s, "instant_payments_banner")
        out = await HANDLERS["BJ-42"](s)
    assert out["counts_written"] >= 1 and "legacy_report_builder" in out["stale"]


# ---- parameters, compare, rollback, promotion ---------------------------------------------------------------------------
async def _set_param(app_client, mk, ck, key, value):
    r = await app_client.post(f"/sam/params33/{key}", headers=mk, json={"value": value})
    assert r.status_code == 200, r.text
    n = r.json()["version"]
    await app_client.post(f"/sam/params33/{key}/{n}/submit", headers=mk)
    assert (await app_client.post(f"/sam/params33/{key}/{n}/approve", headers=ck)).json()["state"] == "approved"
    assert (await app_client.post(f"/sam/params33/{key}/{n}/activate", headers=ck)).json()["state"] == "active"
    return n


async def test_parameters_are_typed_range_checked_two_person_and_readable_as_of_a_date(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    for key, val in (("login.idle_timeout_minutes", 1), ("login.idle_timeout_minutes", "ten"), ("billing.proration_method", "weekly"), ("billing.minimum_charge", "12.345"), ("payments.same_day_ach_limit", "2000000.00"),
                     ("login.blocked_countries", "KP"), ("login.new_device_step_up", "yes"), ("nope", 1)):
        assert (await app_client.post(f"/sam/params33/{key}", headers=mk, json={"value": val})).status_code in (404, 422), (key, val)
    n1 = await _set_param(app_client, mk, ck, "payments.prenote_days", 4)
    n2 = await _set_param(app_client, mk, ck, "payments.prenote_days", 5)
    items = {p["key"]: p for p in (await app_client.get("/sam/params33", headers=mk)).json()["items"]}
    assert items["payments.prenote_days"]["value"] == 5 and items["payments.prenote_days"]["version"] == n2 and len(items) == 22
    h = (await app_client.get("/sam/params33/payments.prenote_days/history", headers=mk)).json()["items"]
    assert h[0]["n"] == n2 and h[0]["checkers"] and h[0]["maker_id"]
    now = (await app_client.get("/sam/governance/param/payments.prenote_days/as-of?at=" + utcnow().date().isoformat(), headers=mk)).json()
    assert now["body"] == {"value": 5}
    assert (await app_client.get("/sam/governance/param/payments.prenote_days/as-of?at=2001-01-01", headers=mk)).json()["body"] is None
    cmp = (await app_client.get(f"/sam/governance/param/payments.prenote_days/compare?a={n1}&b={n2}", headers=mk)).json()
    assert cmp["changes"][0]["path"] == "value" and cmp["changes"][0]["before"] == 4 and cmp["changes"][0]["after"] == 5 and "1 changed" in cmp["summary"]


async def test_high_risk_rollback_waits_for_a_checker_and_restores_the_earlier_value(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    await _set_param(app_client, mk, ck, "payments.payee_cooloff_hours", 12)
    await _set_param(app_client, mk, ck, "payments.payee_cooloff_hours", 48)
    pv = (await app_client.get("/sam/governance/param/payments.payee_cooloff_hours/rollback-preview", headers=mk)).json()
    assert pv["needs_checker"] and pv["changes"][0]["after"] == 12 and pv["changes"][0]["before"] == 48
    assert (await app_client.post("/sam/governance/param/payments.payee_cooloff_hours/rollback", headers=mk, json={"reason": ""})).status_code == 422
    r = await app_client.post("/sam/governance/param/payments.payee_cooloff_hours/rollback", headers=mk, json={"reason": "48 hours hurt new clients"})
    assert r.status_code == 200, r.text
    assert r.json().get("status") == "waiting for a checker", r.text
    items = {p["key"]: p for p in (await app_client.get("/sam/params33", headers=mk)).json()["items"]}
    assert items["payments.payee_cooloff_hours"]["value"] == 48  # nothing changed yet
    rid = next(x["id"] for x in (await app_client.get("/sam/governance/rollback-requests", headers=mk)).json()["items"] if x["key"] == "payments.payee_cooloff_hours")
    assert (await app_client.post(f"/sam/governance/rollback-requests/{rid}/approve", headers=mk)).status_code == 403
    assert (await app_client.post(f"/sam/governance/rollback-requests/{rid}/approve", headers=ck)).json()["status"] == "rolled back"
    items = {p["key"]: p for p in (await app_client.get("/sam/params33", headers=mk)).json()["items"]}
    assert items["payments.payee_cooloff_hours"]["value"] == 12
    hist = (await app_client.get("/sam/governance/history", headers=mk)).json()["items"]
    assert any(x["action"] == "rollback" and x["key"] == "payments.payee_cooloff_hours" for x in hist)


async def test_a_change_set_rolls_back_together_or_not_at_all(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    await _set_param(app_client, mk, ck, "contact.support_phone", "1-800-555-0111")
    await _set_param(app_client, mk, ck, "contact.support_phone", "1-800-555-0122")
    await _set_param(app_client, mk, ck, "links.status_page", "https://status.example/a")
    await _set_param(app_client, mk, ck, "links.status_page", "https://status.example/b")
    bad = await app_client.post("/sam/governance/change-set/rollback", headers=mk, json={"reason": "Both were wrong", "items": [{"kind": "param", "key": "contact.support_phone"}, {"kind": "param", "key": "exit.logout_landing"}]})
    assert bad.status_code == 404  # the second has no earlier version, so the first is not touched either
    items = {p["key"]: p for p in (await app_client.get("/sam/params33", headers=mk)).json()["items"]}
    assert items["contact.support_phone"]["value"] == "1-800-555-0122"
    ok = await app_client.post("/sam/governance/change-set/rollback", headers=mk, json={"reason": "Both were wrong", "items": [{"kind": "param", "key": "contact.support_phone"}, {"kind": "param", "key": "links.status_page"}]})
    assert ok.status_code == 200 and all(i["status"] == "waiting for a checker" for i in ok.json()["items"])  # params are high risk


async def test_promotion_bundles_are_signed_previewed_for_drift_and_imported_as_drafts(app_client):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)
    await _set_param(app_client, mk, ck, "links.academy", "/academy/v2")
    ex = (await app_client.post("/sam/governance/promotion/export", headers=mk, json={"items": [{"kind": "param", "key": "links.academy"}]})).json()
    assert ex["env"] and ex["signature"] and ex["items"][0]["body"] == {"value": "/academy/v2"}
    assert (await app_client.post("/sam/governance/promotion/export", headers=mk, json={"items": [{"kind": "param", "key": "exit.timeout_landing"}]})).status_code == 404
    same = (await app_client.post("/sam/governance/promotion/preview", headers=mk, json={"bundle": ex})).json()
    assert same["signature_ok"] and same["items"][0]["status"] == "same"
    changed = {**ex, "items": [{**ex["items"][0], "body": {"value": "/academy/v3"}}]}
    assert (await app_client.post("/sam/governance/promotion/preview", headers=mk, json={"bundle": changed})).json()["signature_ok"] is False
    assert (await app_client.post("/sam/governance/promotion/import", headers=mk, json={"bundle": changed})).status_code == 422  # tampered
    uat = {"env": "uat", "items": [{"kind": "param", "key": "links.academy", "body": {"value": "/academy/v3"}}]}
    uat["signature"] = __import__("app.domain.sam.gov33", fromlist=["_sign"])._sign(uat["items"], "uat")
    pv = (await app_client.post("/sam/governance/promotion/preview", headers=mk, json={"bundle": uat})).json()
    assert pv["signature_ok"] and pv["items"][0]["status"] == "changed" and "1 changed" in pv["items"][0]["summary"]
    imp = (await app_client.post("/sam/governance/promotion/import", headers=mk, json={"bundle": uat, "target_env": "prod"})).json()
    assert len(imp["drafts"]) == 1
    items = {p["key"]: p for p in (await app_client.get("/sam/params33", headers=mk)).json()["items"]}
    assert items["links.academy"]["value"] == "/academy/v2" and items["links.academy"]["pending"][0]["value"] == "/academy/v3"  # a draft; not live until approved here
    hist = (await app_client.get("/sam/governance/history", headers=mk)).json()["items"]
    assert {"export", "import"} <= {x["action"] for x in hist}


# ---- retention, holds, certificates --------------------------------------------------------------------------------------
async def test_retention_rules_use_the_longest_period_and_show_privacy_conflicts(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    r = (await app_client.get("/sam/retention/rules", headers=h)).json()
    eff = {e["class"]: e for e in r["effective"]}
    assert eff["payment_record"]["days"] == 2555 and eff["marketing_profile"]["days"] == 396
    assert eff["marketing_profile"]["conflicts"] and "marketing_profile_eu" in eff["marketing_profile"]["conflicts"][0]
    assert (await app_client.post("/sam/retention/rules", headers=h, json={"rule": {"key": "x", "class": "nope", "jurisdiction": "US", "days": 5, "trigger": "created", "action": "purge"}})).status_code == 422
    assert (await app_client.post("/sam/retention/rules", headers=h, json={"rule": {"key": "x", "class": "session_log", "jurisdiction": "US", "days": 0, "trigger": "created", "action": "purge"}})).status_code == 422
    assert (await app_client.post("/sam/retention/rules", headers=h, json={"rule": {"key": "x", "class": "session_log", "jurisdiction": "US", "days": 9, "trigger": "created", "action": "purge", "purge_jobs": ["PJ-99"]}})).status_code == 422
    dm = (await app_client.get("/sam/data-map", headers=h)).json()
    assert dm["unclassified"] == {"tables": [], "events": []}
    pay = next(c for c in dm["items"] if c["id"] == "payment_record")
    assert "payment" in pay["tables"] and pay["records"] > 0 and pay["retention_days"] == 2555 and "payment" in pay["events"]


async def test_a_dry_run_changes_nothing_a_held_class_is_skipped_and_bj43_runs_a_dry_run(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    before = (await app_client.get("/sam/data-map", headers=h)).json()["items"]
    held = (await app_client.post("/sam/retention/holds", headers=h, json={"scope_type": "data_class", "scope_id": "session_log", "reason": "Open investigation", "requester": "General counsel", "review_date": "2027-03-01"})).json()["id"]
    run = (await app_client.post("/sam/retention/runs", headers=h, json={"mode": "dry"})).json()
    assert run["status"] == "done" and run["mode"] == "dry" and run["signature"] is None
    assert "session_log" in run["skipped"] and "legal hold" in run["skipped"]["session_log"] and "session_log" not in run["counts"]
    assert "payment_record" in run["skipped"]  # it has a rule but no automatic job, and says so
    after = (await app_client.get("/sam/data-map", headers=h)).json()["items"]
    quiet = ("payment_record", "account_record", "identity_record", "session_log", "security_credential")  # the run itself writes audit and run rows
    assert [c["records"] for c in before if c["id"] in quiet] == [c["records"] for c in after if c["id"] in quiet]
    assert (await app_client.post(f"/sam/retention/holds/{held}/release", headers=h, json={"reason": "Closed"})).json()["status"] == "released"
    async with write_session() as s:
        out = await HANDLERS["BJ-43"](s)
    assert out["run"] and "rollouts" in out
    cert = await app_client.get(f"/sam/retention/runs/{run['id']}/certificate", headers=h)
    assert cert.status_code == 400  # a dry run has no certificate


async def test_a_real_run_needs_a_second_person_and_ends_with_a_signed_certificate(app_client, monkeypatch):
    mk = await login(app_client, None, "platform1", staff=True)
    ck = await login(app_client, None, "platform2", staff=True)

    async def fake_purge(s, code, *, dry_run=True, user_id=None, trigger="manual"):  # noqa: ANN001
        assert dry_run is False
        return SimpleNamespace(counts_json={"login_event": 7, "device": 2}, oldest="2024-01-01", newest="2024-11-30")
    monkeypatch.setattr(rt.purge, "run", fake_purge)
    r = (await app_client.post("/sam/retention/runs", headers=mk, json={"mode": "real", "classes": ["session_log"]})).json()
    assert r["status"] == "pending_approval" and r["total"] == 0
    assert (await app_client.get(f"/sam/retention/runs/{r['id']}/certificate", headers=mk)).status_code == 400
    assert (await app_client.post(f"/sam/retention/runs/{r['id']}/approve", headers=mk)).status_code == 403
    done = (await app_client.post(f"/sam/retention/runs/{r['id']}/approve", headers=ck)).json()
    assert done["status"] == "done" and done["total"] == 18  # PJ-01 and PJ-02 each report 9 under the stub
    assert done["counts"]["session_log"] == {"login_event": 14, "device": 4} and done["signature"] and len(done["keys_hash"]) == 64
    assert done["oldest"] == "2024-01-01" and done["newest"] == "2024-11-30"
    cert = await app_client.get(f"/sam/retention/runs/{r['id']}/certificate", headers=ck)
    assert cert.status_code == 200 and cert.content[:4] == b"%PDF"
    assert (await app_client.post("/sam/retention/runs", headers=mk, json={"mode": "real", "classes": ["nope"]})).status_code == 422
    from app.formats.pdf import signature
    assert done["signature"] == signature(f"{done['id']}|{done['keys_hash']}|{done['total']}")
    async with write_session() as s:
        await s.execute(delete(RetentionRun).where(RetentionRun.id == r["id"]))


async def test_company_and_account_holds_also_stop_the_file_purge_jobs_and_release_together(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    async with read_session() as s:
        cid = await s.scalar(select(Company.id).where(Company.short_code == "NWT")) or await s.scalar(select(Company.id))
    assert (await app_client.post("/sam/retention/holds", headers=h, json={"scope_type": "company", "scope_id": cid, "reason": "", "requester": "Legal", "review_date": "2027-01-01"})).status_code == 422
    assert (await app_client.post("/sam/retention/holds", headers=h, json={"scope_type": "planet", "scope_id": cid, "reason": "Because", "requester": "Legal", "review_date": "2027-01-01"})).status_code == 422
    hid = (await app_client.post("/sam/retention/holds", headers=h, json={"scope_type": "company", "scope_id": cid, "reason": "Subpoena received", "requester": "Legal", "review_date": "2027-01-01"})).json()["id"]
    async with read_session() as s:
        lh = (await s.scalars(select(LegalHold).where(LegalHold.company_id == cid, LegalHold.status == "active"))).all()
        assert any(x.reason == "Subpoena received" for x in lh)
    assert any(x["id"] == hid and x["status"] == "active" for x in (await app_client.get("/sam/retention/holds", headers=h)).json()["items"])
    await app_client.post(f"/sam/retention/holds/{hid}/release", headers=h, json={"reason": "Withdrawn"})
    async with read_session() as s:
        assert not [x for x in (await s.scalars(select(LegalHold).where(LegalHold.company_id == cid, LegalHold.status == "active"))).all() if x.reason == "Subpoena received"]
        assert (await s.get(RetentionHold, hid)).status == "released"
    assert (await app_client.post(f"/sam/retention/holds/{hid}/release", headers=h, json={"reason": "Again"})).status_code == 404


# ---- privacy requests -------------------------------------------------------------------------------------------------
async def _make_user(login_id):
    async with write_session() as s:
        cid = await s.scalar(select(Company.id).limit(1))
        await s.execute(delete(User).where(User.login_id == login_id))
        u = User(company_id=cid, user_type="client", login_id=login_id, display_name="Pat Privacy", email="pat@example.com", mobile="+1 555 0100", status="active", password_hash="x")
        s.add(u)
        await s.flush()
        return u.id, cid


async def test_an_access_request_runs_end_to_end_with_sla_timers(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    uid, _ = await _make_user("privacy_access")
    assert (await app_client.post("/sam/privacy", headers=h, json={"kind": "erase_all", "subject_type": "user", "subject_ref": "privacy_access"})).status_code == 422
    assert (await app_client.post("/sam/privacy", headers=h, json={"kind": "access", "subject_type": "user", "subject_ref": "nobody_here"})).status_code == 404
    eu = (await app_client.post("/sam/privacy", headers=h, json={"kind": "access", "subject_type": "user", "subject_ref": "privacy_access", "jurisdiction": "EU"})).json()
    us = (await app_client.post("/sam/privacy", headers=h, json={"kind": "access", "subject_type": "user", "subject_ref": "privacy_access", "jurisdiction": "US"})).json()
    assert eu["days_left"] in (29, 30) and us["days_left"] in (44, 45) and eu["status"] == "intake"
    rid = us["id"]
    assert (await app_client.post(f"/sam/privacy/{rid}/discover", headers=h, json={})).status_code == 400  # identity first
    assert (await app_client.post(f"/sam/privacy/{rid}/verify", headers=h, json={"method": ""})).status_code == 422
    assert (await app_client.post(f"/sam/privacy/{rid}/verify", headers=h, json={"method": "Called back on the number on file"})).json()["status"] == "verified"
    d = (await app_client.post(f"/sam/privacy/{rid}/discover", headers=h, json={})).json()
    assert any(i["class"] == "identity_record" and "user" in i["tables"] for i in d["inventory"])
    rv = (await app_client.post(f"/sam/privacy/{rid}/review", headers=h, json={})).json()
    assert rv["status"] == "reviewed" and "delete" in rv["plan"]
    f = (await app_client.post(f"/sam/privacy/{rid}/fulfil", headers=h, json={})).json()
    assert f["plan"]["package"]["profile"]["email"] == "pat@example.com" and f["status"] == "fulfilled"
    assert (await app_client.post(f"/sam/privacy/{rid}/close", headers=h, json={})).status_code == 422  # the letter comes first
    assert "A copy is attached" in (await app_client.post(f"/sam/privacy/{rid}/respond", headers=h, json={})).json()["response"]
    c = (await app_client.post(f"/sam/privacy/{rid}/close", headers=h, json={})).json()
    assert c["status"] == "closed" and not c["overdue"]
    listing = (await app_client.get("/sam/privacy", headers=h)).json()
    assert listing["sla_days"]["EU"] == 30 and any(i["id"] == rid for i in listing["items"])
    async with write_session() as s:
        from app.models.gov33 import PrivacyRequest
        await s.execute(delete(PrivacyRequest).where(PrivacyRequest.subject_ref == "privacy_access"))
        await s.execute(delete(User).where(User.id == uid))


async def test_a_deletion_request_anonymises_the_person_but_keeps_what_must_be_kept_and_honours_holds(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    uid, cid = await _make_user("privacy_delete")
    r = (await app_client.post("/sam/privacy", headers=h, json={"kind": "deletion", "subject_type": "user", "subject_ref": "privacy_delete", "jurisdiction": "UK"})).json()
    rid = r["id"]
    await app_client.post(f"/sam/privacy/{rid}/verify", headers=h, json={"method": "Passkey step-up on a video call"})
    await app_client.post(f"/sam/privacy/{rid}/discover", headers=h, json={})
    hold = (await app_client.post("/sam/retention/holds", headers=h, json={"scope_type": "company", "scope_id": cid, "reason": "Regulator inquiry", "requester": "Compliance", "review_date": "2027-02-01"})).json()["id"]
    rv = (await app_client.post(f"/sam/privacy/{rid}/review", headers=h, json={})).json()
    assert rv["conflicts"] and "legal hold" in rv["conflicts"][0] and rv["plan"]["keep"]  # everything is kept while the company is on hold
    await app_client.post(f"/sam/retention/holds/{hold}/release", headers=h, json={"reason": "Inquiry closed"})
    rv = (await app_client.post(f"/sam/privacy/{rid}/review", headers=h, json={})).json()
    assert not any("legal hold" in c for c in rv["conflicts"])
    f = (await app_client.post(f"/sam/privacy/{rid}/fulfil", headers=h, json={})).json()
    assert f["plan"]["anonymised_user"] == uid
    async with read_session() as s:
        u = await s.get(User, uid)
        assert u.display_name == "Deleted user" and u.email is None and u.mobile is None and u.password_hash is None and u.login_id.startswith("deleted-") and u.status == "suspended"
    await app_client.post(f"/sam/privacy/{rid}/respond", headers=h, json={})
    assert (await app_client.post(f"/sam/privacy/{rid}/close", headers=h, json={})).json()["status"] == "closed"
    async with write_session() as s:
        from app.models.gov33 import PrivacyRequest
        await s.execute(delete(PrivacyRequest).where(PrivacyRequest.subject_ref == "privacy_delete"))
        await s.execute(delete(User).where(User.id == uid))


async def test_a_correction_request_changes_only_allowed_fields(app_client):
    h = await login(app_client, None, "platform1", staff=True)
    uid, _ = await _make_user("privacy_fix")
    rid = (await app_client.post("/sam/privacy", headers=h, json={"kind": "correction", "subject_type": "user", "subject_ref": "privacy_fix"})).json()["id"]
    await app_client.post(f"/sam/privacy/{rid}/verify", headers=h, json={"method": "Checked their ID in branch"})
    await app_client.post(f"/sam/privacy/{rid}/discover", headers=h, json={})
    await app_client.post(f"/sam/privacy/{rid}/review", headers=h, json={})
    assert (await app_client.post(f"/sam/privacy/{rid}/fulfil", headers=h, json={"corrections": {"password_hash": "x"}})).status_code == 422
    f = (await app_client.post(f"/sam/privacy/{rid}/fulfil", headers=h, json={"corrections": {"display_name": "Patricia Privacy"}})).json()
    assert f["plan"]["before"] == {"display_name": "Pat Privacy"} and f["plan"]["after"] == {"display_name": "Patricia Privacy"}
    async with write_session() as s:
        from app.models.gov33 import PrivacyRequest
        await s.execute(delete(PrivacyRequest).where(PrivacyRequest.subject_ref == "privacy_fix"))
        await s.execute(delete(User).where(User.id == uid))


async def test_the_privacy_agent_reports_and_proposes_but_never_deletes():
    from app.agents.impl import privacy_admin as pa
    import inspect
    src = inspect.getsource(pa)
    assert "delete(" not in src and "fulfil" not in src  # it can only record an inventory


async def test_access_to_governance_is_limited_to_the_right_staff(app_client):
    aud = await login(app_client, None, "aud1", staff=True)
    assert (await app_client.get("/sam/flags", headers=aud)).status_code == 200
    assert (await app_client.get("/sam/data-map", headers=aud)).status_code == 200
    assert (await app_client.post("/sam/flags/instant_payments_banner/kill", headers=aud, json={"reason": "No right"})).status_code == 403
    assert (await app_client.post("/sam/retention/runs", headers=aud, json={"mode": "dry"})).status_code == 403
    assert (await app_client.post("/sam/privacy", headers=aud, json={"kind": "access", "subject_type": "user", "subject_ref": "x"})).status_code == 403
    cl = await login(app_client, "northwind", "admin1")
    assert (await app_client.get("/sam/flags", headers=cl)).status_code in (401, 403)
    assert (await app_client.get("/sam/privacy", headers=cl)).status_code in (401, 403)


async def _ctx(login_id):
    from app.core.deps import build_ctx
    async with read_session() as r:
        uid = await r.scalar(select(User.id).where(User.login_id == login_id, User.user_type == "bank"))
    async with read_session() as r:
        return await build_ctx(r, uid)


async def test_golden_set_and_a_real_run_of_the_privacy_agent(app_client):
    import app.agents.impl  # noqa: F401
    from app.agents import evals
    from app.agents.platform import run_agent
    from app.models.gov33 import PrivacyRequest

    h = await login(app_client, None, "platform1", staff=True)
    ctx = await _ctx("platform1")
    async with write_session() as s:
        res = await evals.run_set(s, ctx, "AGT-35")
    failed = [x for x in res["cases"] if not x["passed"]]
    assert not failed, failed
    uid, _ = await _make_user("privacy_agent_subj")
    rid = (await app_client.post("/sam/privacy", headers=h, json={"kind": "access", "subject_type": "user", "subject_ref": "privacy_agent_subj"})).json()["id"]
    async with write_session() as s:
        early = await run_agent(s, ctx, "AGT-35", f"Inventory for request {rid}")
    assert "Confirm who is asking" in early["answer"] and not early.get("proposals")
    await app_client.post(f"/sam/privacy/{rid}/verify", headers=h, json={"method": "Called back on the number on file"})
    async with write_session() as s:
        out = await run_agent(s, ctx, "AGT-35", f"Inventory for request {rid}")
    assert "Nothing is deleted" in out["answer"] and "identity record" in out["answer"]
    assert out["proposals"] and out["proposals"][0]["kind"] == "privacy_plan"
    async with read_session() as s:
        assert (await s.get(PrivacyRequest, rid)).status == "verified"  # a proposal changes nothing until a person accepts it
    async with write_session() as s:
        await evals.cleanup(s)
        await s.execute(delete(PrivacyRequest).where(PrivacyRequest.subject_ref == "privacy_agent_subj"))
        await s.execute(delete(User).where(User.id == uid))
