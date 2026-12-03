"""PJ-01..18 and BJ-23..26: every purge job runs as a dry run and for real, keeps what is under legal hold, respects its retention, and writes a purge log."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.core.clock import clock
from app.core.db import read_session, write_session
from app.core.types import uuid7
from app.fileops import purge, registry, service
from app.models.fileops import LegalHold, PurgeLog
from app.models.identity import Company
from app.models.payments import Payment
from tests.conftest import login


@pytest.fixture(scope="module")
async def hs(app_client):
    return {"cfg": await login(app_client, None, "fileops1", staff=True), "appr": await login(app_client, None, "fileops2", staff=True), "client": await login(app_client, "northwind", "treasurer1")}


def test_catalogue_has_all_purge_and_batch_jobs():
    jobs = registry.jobs()
    assert all(f"PJ-{n:02d}" in jobs for n in range(1, 19)) and all(f"BJ-{n}" in jobs for n in (23, 24, 25, 26)) and "BJ-14" not in jobs   # PJ family replaces BJ-14
    assert purge.retention_days("PJ-01") == 30 and purge.retention_days("PJ-14") == 7 * 365 and purge.retention_days("PJ-18") == 0 and purge.retention_days("PJ-16") == 90
    assert set(purge.JOBS) == {f"PJ-{n:02d}" for n in range(1, 19)}


async def test_every_job_runs_dry_and_real_and_logs(app_client, hs):
    c = app_client
    orig = purge.retention_days
    purge.retention_days = lambda code: 0 if code == "PJ-18" else 36500  # every job still runs its whole path, but nothing in the shared test data is old enough to go
    try:
        await _every_job(c, hs)
    finally:
        purge.retention_days = orig


async def _every_job(c, hs):
    items = (await c.get("/fileops/purge/jobs", headers=hs["cfg"])).json()["items"]
    assert len(items) == 18 and next(i for i in items if i["code"] == "PJ-18")["never"] is True
    for code in purge.JOBS:
        d = await c.post(f"/fileops/purge/{code}/run", headers=hs["cfg"], json={"dry_run": True})
        assert d.status_code == 200 and d.json()["status"] == "Completed" and d.json()["dry_run"] is True, (code, d.text)
        r = await c.post(f"/fileops/purge/{code}/run", headers=hs["appr"], json={"dry_run": False})
        assert r.status_code == 200 and r.json()["status"] == "Completed" and r.json()["dry_run"] is False, (code, r.text)
    assert (await c.post("/fileops/purge/PJ-01/run", headers=hs["cfg"], json={"dry_run": False})).status_code == 403                # a real run needs the approver right
    assert (await c.post("/fileops/purge/PJ-01/run", headers=hs["client"], json={"dry_run": True})).status_code == 403
    assert (await c.post("/fileops/purge/PJ-99/run", headers=hs["cfg"], json={})).status_code == 404
    logs = (await c.get("/fileops/purge/logs", headers=hs["cfg"], params={"job": "PJ-18"})).json()["items"]
    assert logs and logs[0]["status"] == "Completed" and logs[0]["counts"].get("note", "").startswith("Retention is 0")                  # audit events are never purged by default


async def _clone_draft(s, company_id: str, age_days: int) -> str:
    src = (await s.scalars(select(Payment).where(Payment.company_id == company_id).limit(1))).first()
    cols = {c.name: getattr(src, c.name) for c in Payment.__table__.columns}
    pid = uuid7()
    cols.update(id=pid, reference=f"OLD{pid[-10:]}", status="Draft", created_at=clock.now() - timedelta(days=age_days))
    s.add(Payment(**cols))
    await s.flush()
    return pid


async def test_retention_chunks_and_legal_hold(app_client, hs):
    c = app_client
    async with write_session() as s:
        nw = (await s.scalars(select(Company).where(func.lower(Company.short_code) == "northwind"))).first()
        mp = (await s.scalars(select(Company).where(func.lower(Company.short_code) == "maple"))).first()
        old_nw = await _clone_draft(s, nw.id, 120)      # older than the 90-day draft retention, on hold below
        old_mp = await _clone_draft(s, mp.id, 120)      # older, not on hold
        young = await _clone_draft(s, mp.id, 10)        # younger than the retention
    # hold on Northwind (placed by one person, cannot be released by the same person)
    h = await c.post("/sam/legal-holds", headers=hs["cfg"], json={"company_id": nw.id, "reason": "Litigation notice"})
    assert h.status_code == 200
    hold_id = h.json()["id"]
    assert (await c.post(f"/sam/legal-holds/{hold_id}/release", headers=hs["cfg"], json={"reason": "Mistake"})).status_code == 403   # needs approver right
    dry = (await c.post("/fileops/purge/PJ-16/run", headers=hs["cfg"], json={"dry_run": True})).json()
    assert dry["counts"]["payment"] >= 1 and dry["skipped_hold"] >= 1 and dry["oldest"]
    async with read_session() as s:
        assert {old_nw, old_mp, young} <= set((await s.scalars(select(Payment.id))).all())                                      # a dry run removes nothing
    real = (await c.post("/fileops/purge/PJ-16/run", headers=hs["appr"], json={"dry_run": False})).json()
    assert real["counts"]["payment"] >= 1
    async with read_session() as s:
        left = set((await s.scalars(select(Payment.id))).all())
        assert old_nw in left and young in left and old_mp not in left                                                          # held and young stay; old and free goes
    # release by a different person, then it goes
    rel = await c.post(f"/sam/legal-holds/{hold_id}/release", headers=hs["appr"], json={"reason": "Matter closed"})
    assert rel.status_code == 200 and rel.json()["status"] == "released"
    await c.post("/fileops/purge/PJ-16/run", headers=hs["appr"], json={"dry_run": False})
    async with read_session() as s:
        left = set((await s.scalars(select(Payment.id))).all())
        assert old_nw not in left and young in left
        assert await s.scalar(select(func.count()).select_from(PurgeLog).where(PurgeLog.job_code == "PJ-16", PurgeLog.dry_run.is_(False))) >= 2
        assert (await s.scalar(select(func.count()).select_from(LegalHold).where(LegalHold.status == "active"))) == 0
    async with write_session() as s:
        await s.execute(update(Payment).where(Payment.id == young).values(created_at=clock.now() - timedelta(days=200)))
    # the retention setting is honoured: a longer retention keeps what a shorter one would remove
    orig = purge.retention_days
    purge.retention_days = lambda code: 400 if code == "PJ-16" else orig(code)
    try:
        async with write_session() as s:
            r = await purge.run(s, "PJ-16", dry_run=True)
            assert r.counts_json.get("payment", 0) == 0 and r.retention_days == 400
    finally:
        purge.retention_days = orig
    async with write_session() as s:
        r = await purge.run(s, "PJ-16", dry_run=False)
        assert r.counts_json["payment"] == 1


async def test_old_logs_go_and_new_ones_stay():
    from app.models.identity import LoginEvent
    old, new = uuid7(), uuid7()
    async with write_session() as s:
        for i, days in ((old, 800), (new, 5)):
            s.add(LoginEvent(id=i, at=clock.now() - timedelta(days=days), login_id="x", outcome="success", ip="1.1.1.1"))
    async with write_session() as s:
        r = await purge.run(s, "PJ-02", dry_run=False)
        assert r.counts_json["login_event"] >= 1
    async with read_session() as s:
        ids = set((await s.scalars(select(LoginEvent.id))).all())
    assert old not in ids and new in ids


async def test_batch_jobs_run():
    async with write_session() as s:
        for code in ("BJ-23", "BJ-24", "BJ-25", "BJ-26"):
            run = await service.run_job(s, code, trigger="manual")
            assert run.status == "Completed", (code, run.error)
        assert run.params_json["result"]["service_records"] >= 0 and "count_records" in run.params_json["result"]
        pj = await service.run_job(s, "PJ-12", trigger="manual")
        assert pj.status == "Completed"
