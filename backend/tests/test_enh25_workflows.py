"""Phase 25 / file workflows: connections, designer checks, test runs, approval, real runs, retries, failures and the scheduler."""
from __future__ import annotations

import shutil

import pytest
from sqlalchemy import delete, select

from app.core.db import read_session, write_session
from app.core.db import write_session as _ws
from app.fileops import channels, workflows as wfe
from app.models.fileops import ConfigChange, FileEndpoint, FileWorkflow, TibcoMessage, WorkflowRun
from tests.conftest import login

SFTP, BOX = "EP-T-SFTP", "EP-T-BOX"


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"cfg": await login(app_client, None, "fileops1", staff=True), "appr": await login(app_client, None, "fileops2", staff=True), "client": await login(app_client, "northwind", "treasurer1")}


def _ep(code, kind, **kw):
    base = {"code": code, "name": f"Test {code}", "kind": kind, "direction": "both", "host": "sftp.test.example" if kind in ("sftp", "ftp") else None, "remote_path": "/in" if kind == "sftp" else "T.MAILBOX",
            "username": None, "secret_ref": "sftp/test-key" if kind == "sftp" else None, "timeout_s": 10, "retries": 2, "retry_delay_s": 30, "status": "active", "owner_team": "FileOps", "reason": "Test setup"}
    return {**base, **kw}


async def _approve(c, hs, change_id: str) -> dict:
    r = await c.post(f"/config-changes/{change_id}/approve", headers=hs["appr"], json={})
    assert r.status_code == 200, r.text
    return r.json()


async def _wipe():
    async with write_session() as s:
        codes = [w.code for w in (await s.scalars(select(FileWorkflow).where(FileWorkflow.name.like("ZZ %")))).all()]
        await s.execute(delete(WorkflowRun).where(WorkflowRun.workflow_code.in_(codes)))
        await s.execute(delete(FileWorkflow).where(FileWorkflow.code.in_(codes)))
        await s.execute(delete(FileEndpoint).where(FileEndpoint.code.in_([SFTP, BOX])))
        await s.execute(delete(ConfigChange).where(ConfigChange.object_key.in_([SFTP, BOX, *codes])))
        await s.execute(delete(TibcoMessage).where(TibcoMessage.destination == "T.MAILBOX"))
    for code in (SFTP, BOX):
        shutil.rmtree(channels.root() / "endpoints" / code.lower(), ignore_errors=True)
    shutil.rmtree(channels.root() / "tibco" / "outbound" / "T.MAILBOX", ignore_errors=True)
    shutil.rmtree(channels.root() / "tibco" / "inbound" / "T.MAILBOX", ignore_errors=True)


async def test_connections_need_approval_and_can_be_tested(app_client, hs):
    c = app_client
    await _wipe()
    try:
        assert (await c.get("/fileops/endpoints", headers=hs["client"])).status_code == 403
        meta = (await c.get("/fileops/workflow-meta", headers=hs["cfg"])).json()
        assert {k["kind"] for k in meta["kinds"]} >= {"sftp", "ftp", "tibco_mailbox"} and {s["type"] for s in meta["step_types"]} == {"decrypt", "process", "rename", "send", "notify"}
        assert any(i["id"] == "FI-067" for i in meta["interfaces"]) and all(t["id"] for t in meta["templates"])
        assert any(e["code"] == "EP-PARTNER-SFTP" for e in meta["endpoints"])                                                        # the starter connections are there
        bad = await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(SFTP, "sftp", host=None))
        assert bad.status_code == 422 and "host" in bad.text.lower()                                                                 # an SFTP server needs a host
        bad = await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(SFTP, "sftp", secret_ref="my password is hunter2"))
        assert bad.status_code == 422                                                                                                # a secret itself is never accepted, only its name
        bad = await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(BOX, "http", direction="both"))
        assert bad.status_code == 422                                                                                                # HTTP can only send
        ch = (await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(SFTP, "sftp"))).json()
        assert ch["status"] == "pending"
        assert SFTP not in [e["code"] for e in (await c.get("/fileops/endpoints", headers=hs["cfg"])).json()["items"]]               # nothing exists until approved
        assert (await c.post(f"/config-changes/{ch['id']}/approve", headers=hs["cfg"], json={})).status_code in (403, 422, 409)      # the maker cannot approve
        await _approve(c, hs, ch["id"])
        await _approve(c, hs, (await c.post("/fileops/endpoints", headers=hs["cfg"], json=_ep(BOX, "tibco_mailbox"))).json()["id"])
        items = {e["code"]: e for e in (await c.get("/fileops/endpoints", headers=hs["cfg"])).json()["items"]}
        assert items[SFTP]["secret_ref"] == "sftp/test-key" and items[SFTP]["secret_rotated_at"] and "password" not in str(items[SFTP]).lower()
        t = (await c.post(f"/fileops/endpoints/{SFTP}/test", headers=hs["cfg"])).json()
        assert t["ok"] is True
        await c.post(f"/fileops/endpoints/{SFTP}/simulate", headers=hs["cfg"], json={"simulate": "unreachable"})
        t = (await c.post(f"/fileops/endpoints/{SFTP}/test", headers=hs["cfg"])).json()
        assert t["ok"] is False and "Could not reach" in t["detail"]
        await c.post(f"/fileops/endpoints/{SFTP}/simulate", headers=hs["cfg"], json={"simulate": "auth_failed"})
        assert "refused the sign-in" in (await c.post(f"/fileops/endpoints/{SFTP}/test", headers=hs["cfg"])).json()["detail"]
        await c.post(f"/fileops/endpoints/{SFTP}/simulate", headers=hs["cfg"], json={"simulate": "ok"})
        edit = await c.put(f"/fileops/endpoints/{SFTP}", headers=hs["cfg"], json=_ep(SFTP, "sftp", retries=4, reason="More patience"))
        assert edit.json()["status"] == "pending" and {d["path"] for d in edit.json()["review_json"]["diff"]} == {"retries"}
    finally:
        pass


async def test_designer_checks(app_client, hs):
    c = app_client
    good = {"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["06:00"], "business_days_only": True}}, "source": {"type": "endpoint", "endpoint": SFTP, "pattern": "*.csv"},
            "steps": [{"type": "rename", "pattern": "{stem}_{yyyymmdd}.{ext}"}, {"type": "send", "endpoint": BOX, "name": "{name}"}]}
    r = (await c.post("/fileops/workflows/check", headers=hs["cfg"], json={"name": "ZZ ok", "definition": good})).json()
    assert r["problems"] == [] and len(r["next_runs"]) == 5
    assert all(x.endswith("06:00") for x in r["next_runs"])                                                                          # six every business morning
    bad = (await c.post("/fileops/workflows/check", headers=hs["cfg"], json={"name": "", "definition": {"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["25:99"]}}, "source": {"type": "endpoint", "endpoint": "NOPE"},
                                                                                                        "steps": [{"type": "process", "interface": "FI-032"}, {"type": "send", "endpoint": BOX, "name": "{bogus}"}, {"type": "decrypt"}]}})).json()
    text = " | ".join(bad["problems"])
    assert "name" in text and "hours and minutes" in text and "connection the file comes from" in text and "outgoing interface" in text and "{bogus}" in text and "decrypt must come before" in text
    only_extract = (await c.post("/fileops/workflows/check", headers=hs["cfg"], json={"name": "x", "definition": {"trigger": {"kind": "manual"}, "source": {"type": "extract", "extract": "sample"}, "steps": [{"type": "rename", "pattern": "x"}]}})).json()
    assert any("goes nowhere" in p or "does nothing" in p for p in only_extract["problems"])
    waits = (await c.post("/fileops/workflows/check", headers=hs["cfg"], json={"name": "x", "definition": {"trigger": {"kind": "file_arrival"}, "source": {"type": "extract", "extract": "sample"}, "steps": [{"type": "send", "endpoint": BOX}]}})).json()
    assert any("no files to wait for" in p for p in waits["problems"])


async def test_test_run_then_live_run_retry_and_failure(app_client, hs):
    c = app_client
    defn = {"trigger": {"kind": "manual"}, "source": {"type": "endpoint", "endpoint": SFTP, "pattern": "*.txt"},
            "steps": [{"type": "rename", "pattern": "{stem}_{yyyymmdd}.{ext}"}, {"type": "send", "endpoint": BOX, "destination": "T.MAILBOX", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}
    w = (await c.post("/fileops/workflows", headers=hs["cfg"], json={"name": "ZZ relay", "definition": defn})).json()
    code = w["code"]
    assert w["status"] == "draft"
    await c.post(f"/fileops/endpoints/{SFTP}/drop", headers=hs["cfg"], data={"text": "hello\nworld\n", "name": "pay.txt"})
    # a draft can only be tested; a test run leaves the file where it is and writes to the test folder
    live_on_draft = await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": False})
    assert live_on_draft.status_code in (409, 422)
    r = (await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": True})).json()
    assert r["status"] == "Completed" and r["test"] is True and r["counts"]["ok"] == 1
    assert [s["status"] for s in r["steps"] if s["type"] in ("rename", "send")] == ["ok", "ok"] and "Test copy" in next(x for x in r["steps"] if x["type"] == "send")["detail"]
    inbound = [f["name"] for f in (await c.get(f"/fileops/endpoints/{SFTP}/files", headers=hs["cfg"], params={"folder": "inbound"})).json()["items"]]
    assert inbound == ["pay.txt"]                                                                                                   # untouched
    assert not (await c.get(f"/fileops/endpoints/{BOX}/files", headers=hs["cfg"], params={"folder": "outbound"})).json()["items"]
    async with read_session() as s:
        assert not (await s.scalars(select(TibcoMessage).where(TibcoMessage.destination == "T.MAILBOX"))).all()                   # a test run sends no TIBCO message
    # make it live (needs a second person)
    act = (await c.post(f"/fileops/workflows/{code}/activate", headers=hs["cfg"], json={"reason": "Go live"})).json()
    assert act["status"] == "pending" and act["risk"] == "medium"
    assert (await c.get(f"/fileops/workflows/{code}", headers=hs["cfg"])).json()["status"] == "draft"
    await _approve(c, hs, act["id"])
    assert (await c.get(f"/fileops/workflows/{code}", headers=hs["cfg"])).json()["status"] == "active"
    # live run: the file is sent, logged on TIBCO and archived
    r = (await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": False})).json()
    assert r["status"] == "Completed" and not r["test"]
    sent = next(s for s in r["steps"] if s["type"] == "send")
    assert sent["status"] == "ok" and sent["attempts"] == 1 and r["files"][0]["final_name"].startswith("pay_") and r["files"][0]["final_name"].endswith(".txt")
    assert [f["name"] for f in (await c.get(f"/fileops/endpoints/{BOX}/files", headers=hs["cfg"], params={"folder": "outbound"})).json()["items"]] == [r["files"][0]["final_name"]]
    assert [f["name"] for f in (await c.get(f"/fileops/endpoints/{SFTP}/files", headers=hs["cfg"], params={"folder": "archive"})).json()["items"]][0].endswith("pay.txt")
    async with read_session() as s:
        msgs = (await s.scalars(select(TibcoMessage).where(TibcoMessage.destination == "T.MAILBOX"))).all()
        assert len(msgs) == 1 and msgs[0].headers_json["workflow"] == code
    # one dropped send, then success: the connection retries
    await c.post(f"/fileops/endpoints/{BOX}/simulate", headers=hs["cfg"], json={"simulate": "ok", "fail_next": 1})
    await c.post(f"/fileops/endpoints/{SFTP}/drop", headers=hs["cfg"], data={"text": "again\n", "name": "retry.txt"})
    r = (await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": False})).json()
    sent = next(s for s in r["steps"] if s["type"] == "send")
    assert r["status"] == "Completed" and sent["attempts"] == 2 and sent["waited_s"] == 30 and "after 2 tries" in sent["detail"]
    # a server that keeps failing: the run fails, the file goes to the error folder and the team is told
    await c.post(f"/fileops/endpoints/{BOX}/simulate", headers=hs["cfg"], json={"simulate": "ok", "fail_next": 9})
    await c.post(f"/fileops/endpoints/{SFTP}/drop", headers=hs["cfg"], data={"text": "doomed\n", "name": "doomed.txt"})
    r = (await c.post(f"/fileops/workflows/{code}/run", headers=hs["cfg"], json={"test": False})).json()
    assert r["status"] == "Failed" and "Tried 3 times" in r["error"] and r["files"][0]["outcome"] == "failed"
    assert [f["name"] for f in (await c.get(f"/fileops/endpoints/{SFTP}/files", headers=hs["cfg"], params={"folder": "error"})).json()["items"]][0].endswith("doomed.txt")
    runs = (await c.get("/fileops/workflow-runs", headers=hs["cfg"], params={"workflow": code})).json()["items"]
    assert [x["status"] for x in runs][:3] == ["Failed", "Completed", "Completed"]
    await c.post(f"/fileops/endpoints/{BOX}/simulate", headers=hs["cfg"], json={"simulate": "ok", "fail_next": 0})
    # pause and resume
    assert (await c.post(f"/fileops/workflows/{code}/pause", headers=hs["cfg"])).json()["status"] == "paused"
    assert (await c.post(f"/fileops/workflows/{code}/pause", headers=hs["cfg"])).status_code == 409
    assert (await c.post(f"/fileops/workflows/{code}/resume", headers=hs["cfg"])).json()["status"] == "active"
    # a live change goes for approval and shows what is different
    new = {**defn, "steps": [*defn["steps"][:1], {"type": "send", "endpoint": BOX, "destination": "T.MAILBOX", "name": "X_{name}"}, defn["steps"][2]]}
    ch = await c.put(f"/fileops/workflows/{code}", headers=hs["cfg"], json={"name": "ZZ relay", "definition": new, "reason": "Prefix names"})
    assert ch.json()["saved"] is False and ch.json()["change"]["status"] == "pending"
    assert (await c.put(f"/fileops/workflows/{code}", headers=hs["cfg"], json={"name": "ZZ relay", "definition": new})).status_code == 422   # a reason is needed


async def test_scheduler_runs_what_is_due_once(app_client, hs):
    c = app_client
    # file arrival
    arrival = {"trigger": {"kind": "file_arrival"}, "source": {"type": "endpoint", "endpoint": SFTP, "pattern": "ARR_*"}, "steps": [{"type": "send", "endpoint": BOX, "destination": "T.MAILBOX", "name": "{name}"}]}
    a = (await c.post("/fileops/workflows", headers=hs["cfg"], json={"name": "ZZ arrival", "definition": arrival})).json()["code"]
    # schedule: a time that has already passed today, every day
    sched = {"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["00:00"], "business_days_only": False}}, "source": {"type": "extract", "extract": "sample"},
             "steps": [{"type": "send", "endpoint": BOX, "destination": "T.MAILBOX", "name": "{name}"}]}
    b = (await c.post("/fileops/workflows", headers=hs["cfg"], json={"name": "ZZ schedule", "definition": sched})).json()["code"]
    # chained
    after = {"trigger": {"kind": "after", "after": [b]}, "source": {"type": "extract", "extract": "sample"}, "steps": [{"type": "rename", "pattern": "after_{name}"}, {"type": "send", "endpoint": BOX, "destination": "T.MAILBOX", "name": "{name}"}]}
    d = (await c.post("/fileops/workflows", headers=hs["cfg"], json={"name": "ZZ after", "definition": after})).json()["code"]
    for code in (a, b, d):
        act = (await c.post(f"/fileops/workflows/{code}/activate", headers=hs["cfg"], json={"reason": "Schedule test"})).json()
        await _approve(c, hs, act["id"])
    async with write_session() as s:
        first = await wfe.tick(s)
    assert first["workflows"] == 2                                                                                                   # the schedule is due, and the workflow chained after it follows in the same pass
    async with write_session() as s:
        second = await wfe.tick(s)
    assert second["workflows"] == 0                                                                                                  # neither repeats

    await c.post(f"/fileops/endpoints/{SFTP}/drop", headers=hs["cfg"], data={"text": "x\n", "name": "ARR_1.txt"})
    await c.post(f"/fileops/endpoints/{SFTP}/drop", headers=hs["cfg"], data={"text": "x\n", "name": "OTHER.txt"})
    async with write_session() as s:
        fourth = await wfe.tick(s)
    assert fourth["workflows"] == 1
    runs = {r["workflow_code"]: r for r in (await c.get("/fileops/workflow-runs", headers=hs["cfg"])).json()["items"]}
    assert runs[a]["trigger"] == "file_arrival" and runs[a]["counts"]["files"] == 1 and runs[b]["trigger"] == "schedule" and runs[d]["trigger"] == "after"
    left = [f["name"] for f in (await c.get(f"/fileops/endpoints/{SFTP}/files", headers=hs["cfg"], params={"folder": "inbound"})).json()["items"]]
    assert left == ["OTHER.txt"]                                                                                                     # the pattern only took the file it was meant to
    await _wipe()


async def test_configurable_partner_feeds_build_in_their_layout_and_use_a_workflow(app_client):
    """FOPS-36: XAA and Diamond each have a sample layout, a feed and a paused workflow that sends through their own TIBCO mailbox."""
    from sqlalchemy import select
    from app.fileops import codec, feeds, registry, workflows as wf
    from app.models.fileops import FileWorkflow
    assert feeds.validate_catalogue() == []
    async with write_session() as s:
        name, data, n = await feeds.build(s, "FEED-XAA-ACCOUNTS")
        lay = registry.get_layout("XAA-SAMPLE-fixed")
        recs = codec.split_records(data, lay)
        assert name.startswith("XAA_ACCOUNTS_") and n > 0 and len(recs) == n + 2                    # header + details + trailer
        assert codec.parse_record(recs[-1], lay, codec.identify(recs[-1], lay))["count"] == n
        name2, data2, n2 = await feeds.build(s, "FEED-DIAMOND-PAYMENTS")
        assert name2.endswith(".csv") and data2.decode().splitlines()[0] == "ref,kind,amount,status" and n2 == len(data2.decode().splitlines()) - 1
        rows = {w.code: w for w in (await s.scalars(select(FileWorkflow))).all()}
        assert rows["WF-004"].status == "paused" and rows["WF-005"].definition_json["source"]["extract"] == "feed:FEED-DIAMOND-PAYMENTS"
        run = await wf.run(s, rows["WF-004"], trigger="manual", test=True)
        assert run.status == "Completed", run.error
