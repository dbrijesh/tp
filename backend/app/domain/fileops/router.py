"""FileOps console API (SPEC_ENHANCEMENTS 5.6, 11.1 FILEOPS). Bank staff only."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import zipfile
from datetime import timedelta

import yaml
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.core.types import utcnow, uuid7
from app.fileops import channels, codec, pipeline, registry, service, sim
from app.models.fileops import (ConfigBundle, ConfigChange, ControlTotal, FileInstance, Interface, JobRun, JobStepRun, Layout, LayoutVersion, LoadRegistry, Partner, PartnerContact,
                                RejectRecord, SlaEvent, StaffNotice, TibcoMessage)
from app.sam import config as cfg

router = APIRouter(prefix="/fileops", tags=["fileops"])
cc_router = APIRouter(tags=["config"])


def _guard(fn):  # noqa: ANN001, ANN202
    async def inner(*a, **k):  # noqa: ANN002, ANN003
        try:
            return await fn(*a, **k)
        except pipeline.StageFailure as e:
            raise AppError("VALIDATION_ERROR", e.msg) from e
    inner.__name__ = fn.__name__
    return inner


# ---- interfaces ---------------------------------------------------------------------------------------------------
@router.get("/interfaces")
async def list_interfaces(partner: str | None = None, direction: str | None = None, fmt: str | None = None, q: str | None = None, state: str | None = None, team: str | None = None,
                          ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-21: catalogue with today's SLA state per interface."""
    bd = clock.today().isoformat()
    sla = {r.interface_code: r.state for r in (await db.scalars(select(SlaEvent).where(SlaEvent.business_date == bd))).all()}
    rows = {r.code: r for r in (await db.scalars(select(Interface))).all()}
    out = []
    for code, i in registry.interfaces().items():
        r = rows.get(code)
        if partner and i["partner"] != partner or direction and i["direction"] != direction or fmt and fmt.lower() not in i["format"].lower() or team and i["owner_team"] != team:
            continue
        if q and q.lower() not in (code + i["name"] + (i.get("host_file_name") or "")).lower():  # FOPS-35: the host file name is searchable
            continue
        st = sla.get(code, "Expected")
        if state and st != state:
            continue
        out.append({"id": code, "name": i["name"], "partner": i["partner"], "direction": i["direction"], "format": i["format"], "frequency": i.get("frequency_text"), "owner_team": i["owner_team"],
                    "layout": i["layout"], "handler": i["handler"], "paused": bool(r and r.paused), "status": r.status if r else "active", "version": r.version if r else 1, "sla_state": st,
                    "sla": i.get("sla", {}), "loads_into": i.get("loads_into", []), "host_file_name": i.get("host_file_name")})
    return {"items": out, "total": len(out)}


@router.get("/interfaces/{code}")
async def interface_detail(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    i = registry.interfaces().get(code)
    row = await db.scalar(select(Interface).where(Interface.code == code))
    if i is None or row is None:
        raise AppError("NOT_FOUND", "Interface not found.")
    runs = (await db.scalars(select(JobRun).where(JobRun.job_code == code, JobRun.sandbox.is_(False)).order_by(JobRun.started_at.desc()).limit(90))).all()
    hist = [{"started_at": r.started_at.isoformat(), "status": r.status, "records": (r.counts_json or {}).get("read", 0), "rejects": (r.counts_json or {}).get("rejected", 0), "by_account_type": (r.counts_json or {}).get("by_account_type"),
             "seconds": (r.ended_at - r.started_at).total_seconds() if r.ended_at else None} for r in reversed(runs)]
    upstream = [a for a, b in registry.dag_edges() if b == code]
    downstream = [b for a, b in registry.dag_edges() if a == code]
    return {**to_dict(row), "config": row.config_json, "runs": hist, "upstream": upstream, "downstream": downstream, "paused": row.paused, "host_file_name": i.get("host_file_name"), "account_types": i.get("account_types"),
            "layout": registry.layouts().get(i["layout"], {}).get("kind")}


class IfaceChange(BaseModel):
    config: dict
    effective_at: str | None = None
    reason: str = Field(min_length=3, max_length=300)


@router.put("/interfaces/{code}")
async def change_interface(code: str, body: IfaceChange, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-29: configuration changes are maker-checker, versioned with a diff and an effective date."""
    row = await db.scalar(select(Interface).where(Interface.code == code))
    if row is None:
        raise AppError("NOT_FOUND")
    ch = await cfg.propose(db, ctx, "interface", "interface", code, f"{code}: {body.reason}", row.config_json, body.config, effective_at=body.effective_at)
    return to_dict(ch)


@router.post("/interfaces/{code}/run")
async def run_interface(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    if code not in registry.interfaces():
        raise AppError("NOT_FOUND")
    runs = await service.run_now(db, code, ctx.user_id)
    await audit(db, ctx, "fileops.interface.run", "interface", code)
    return {"runs": [to_dict(r) for r in runs]}


@router.post("/interfaces/{code}/test-file")
async def test_file(code: str, file: UploadFile = File(...), ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-32: check a file without loading it. Runs every stage except load and post-processing and returns the results report."""
    iface = registry.interfaces().get(code)
    if iface is None:
        raise AppError("NOT_FOUND")
    if iface["direction"] == "out":
        raise AppError("VALIDATION_ERROR", f"{code} sends files out. Choose an interface that receives them.")
    data = await file.read()
    if len(data) > 20_000_000:
        raise AppError("VALIDATION_ERROR", "The file is larger than 20 MB. Split it and try again.")
    run = await pipeline.process_file(db, code, file.filename or "upload.txt", data, trigger="manual", test=True, requested_by=ctx.user_id, channel="local")
    await audit(db, ctx, "fileops.interface.test_file", "interface", code, after={"run": run.id, "status": run.status})
    return {"run": to_dict(run), "report": (run.params_json or {}).get("test_results")}


@router.get("/runs/{rid}/test-results")
async def test_results(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    run = await db.get(JobRun, rid)
    rep = (run.params_json or {}).get("test_results") if run else None
    if rep is None:
        raise AppError("NOT_FOUND", "This run is not a test run.")
    return rep


@router.post("/interfaces/{code}/test-pack")
async def test_pack(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-34: a test file for the partner's integration testing, built from current data and marked as a test. Goes to the test-packs folder, never to the partner's channel."""
    iface = registry.interfaces().get(code)
    if iface is None or iface["direction"] != "out":
        raise AppError("VALIDATION_ERROR", "Test packs are for interfaces that send files out.")
    run = await service.run_outbound(db, code, user_id=ctx.user_id, test=True)
    await audit(db, ctx, "fileops.interface.test_pack", "interface", code, after={"run": run.id, "status": run.status})
    return to_dict(run)


@router.post("/interfaces/{code}/pause")
async def pause(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(Interface).where(Interface.code == code))
    if row is None:
        raise AppError("NOT_FOUND")
    row.paused = True
    await audit(db, ctx, "fileops.interface.pause", "interface", code)
    return {"paused": True}


@router.post("/interfaces/{code}/resume")
async def resume(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    row = await db.scalar(select(Interface).where(Interface.code == code))
    if row is None:
        raise AppError("NOT_FOUND")
    row.paused = False
    runs = await service.poll_interface(db, code, trigger="manual", user_id=ctx.user_id)  # queued files process in order
    await audit(db, ctx, "fileops.interface.resume", "interface", code)
    return {"paused": False, "processed": len(runs)}


@router.post("/partners/{code}/pause")
async def pause_partner(code: str, paused: bool = True, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await db.scalar(select(Partner).where(Partner.code == code))
    if p is None:
        raise AppError("NOT_FOUND")
    p.paused = paused
    await audit(db, ctx, "fileops.partner.pause" if paused else "fileops.partner.resume", "partner", code)
    return {"paused": paused}


class Backfill(BaseModel):
    from_date: str
    to_date: str
    preview: bool = True


@router.post("/interfaces/{code}/backfill")
async def backfill(code: str, body: Backfill, ctx: Ctx = Depends(require_bo("bo.fileops.reverse")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-18: preview what a rerun for a date range would change; executing needs maker-checker."""
    from datetime import date
    a, b = date.fromisoformat(body.from_date), date.fromisoformat(body.to_date)
    if b < a or (b - a).days > 31:
        raise AppError("VALIDATION_ERROR", "Choose a range of at most 31 days.")
    days = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    existing = (await db.scalars(select(JobRun).where(JobRun.job_code == code, JobRun.as_of_date.in_(days), JobRun.status.in_(("Completed", "Completed with rejects"))))).all()
    preview = {"dates": days, "will_replace": [{"date": r.as_of_date, "run_id": r.id, "loaded": (r.counts_json or {}).get("loaded", 0)} for r in existing]}
    if body.preview:
        return preview
    ch = await cfg.propose(db, ctx, "backfill", "interface", code, f"Backfill {code} {body.from_date} to {body.to_date}", {}, {"dates": days})
    return {"change_id": ch.id, **preview}


# ---- runs ---------------------------------------------------------------------------------------------------------
@router.get("/runs")
async def list_runs(interface: str | None = None, status: str | None = None, file: str | None = None, limit: int = Query(100, le=500), ctx: Ctx = Depends(require_bo("bo.fileops.view")),
                    db: AsyncSession = Depends(get_db, scope="function")):
    q = select(JobRun).order_by(JobRun.started_at.desc()).limit(limit)
    if interface:
        q = q.where(JobRun.job_code == interface)
    if status:
        q = q.where(JobRun.status == status)
    if file:  # FOPS-35: find a run by the host file name (the name the host gave it) or by the name of the file that arrived
        term = file.strip().lower()
        by_host = [c for c, i in registry.interfaces().items() if term in (i.get("host_file_name") or "").lower()]
        by_file = select(FileInstance.id).where(func.lower(FileInstance.name).like(f"%{term}%"))
        q = q.where(or_(JobRun.job_code.in_(by_host), JobRun.file_instance_id.in_(by_file)))
    rows = (await db.scalars(q)).all()
    names = {f.id: f.name for f in (await db.scalars(select(FileInstance).where(FileInstance.id.in_([r.file_instance_id for r in rows if r.file_instance_id])))).all()} if rows else {}
    return {"items": [{**to_dict(r), "file_name": names.get(r.file_instance_id), "host_file_name": (registry.interfaces().get(r.job_code) or {}).get("host_file_name")} for r in rows]}


@router.get("/runs/{rid}")
async def run_detail(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(JobRun, rid)
    if r is None:
        raise AppError("NOT_FOUND")
    steps = (await db.scalars(select(JobStepRun).where(JobStepRun.run_id == rid).order_by(JobStepRun.seq))).all()
    rejects = (await db.scalars(select(RejectRecord).where(RejectRecord.run_id == rid).limit(200))).all()
    cts = (await db.scalars(select(ControlTotal).where(ControlTotal.run_id == rid))).all()
    reg = await db.scalar(select(LoadRegistry).where(LoadRegistry.run_id == rid))
    return {**to_dict(r), "steps": [to_dict(x) for x in steps], "rejects": [to_dict(x) for x in rejects], "control_totals": [to_dict(x) for x in cts],
            "load": to_dict(reg, exclude={"undo_json"}) if reg else None}


@router.post("/runs/{rid}/restart")
async def restart(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(JobRun, rid)
    if r is None:
        raise AppError("NOT_FOUND")
    try:
        out = await pipeline.restart_run(db, r, ctx.user_id)
    except pipeline.StageFailure as e:
        raise AppError("INVALID_TRANSITION", e.msg) from e
    await audit(db, ctx, "fileops.run.restart", "job_run", rid)
    return to_dict(out)


@router.post("/runs/{rid}/cancel")
async def cancel(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(JobRun, rid)
    if r is None:
        raise AppError("NOT_FOUND")
    try:
        return to_dict(await pipeline.cancel_run(db, r))
    except pipeline.StageFailure as e:
        raise AppError("INVALID_TRANSITION", e.msg) from e


@router.post("/runs/{rid}/reverse")
async def reverse(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.reverse")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(JobRun, rid)
    if r is None:
        raise AppError("NOT_FOUND")
    try:
        return await pipeline.reverse_load(db, r, ctx)
    except pipeline.StageFailure as e:
        raise AppError("INVALID_TRANSITION", e.msg) from e


@router.get("/runs/{rid}/file")
async def download_original(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(JobRun, rid)
    fi = await db.get(FileInstance, r.file_instance_id) if r and r.file_instance_id else None
    if fi is None or not fi.path:
        raise AppError("NOT_FOUND", "The original file is not available.")
    from pathlib import Path
    p = Path(fi.path)
    if not p.exists():
        raise AppError("NOT_FOUND", "The original file is not available.")
    return Response(p.read_bytes(), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{fi.name}"'})


# ---- rejects / repair queue --------------------------------------------------------------------------------------------------
@router.get("/rejects")
async def list_rejects(status: str = "open", interface: str | None = None, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(RejectRecord).where(RejectRecord.status == status).order_by(RejectRecord.created_at).limit(500)
    if interface:
        q = q.where(RejectRecord.interface_code == interface)
    now = utcnow()
    return {"items": [{**to_dict(r), "age_hours": round((now - r.created_at).total_seconds() / 3600, 1)} for r in (await db.scalars(q)).all()]}


class Repair(BaseModel):
    values: dict


@router.post("/rejects/{rid}/repair")
async def repair(rid: str, body: Repair, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(RejectRecord, rid)
    if r is None or r.status != "open":
        raise AppError("NOT_FOUND", "That reject is not open.")
    try:
        await pipeline.repair_reject(db, r, body.values, ctx.user_id)
    except pipeline.StageFailure as e:
        raise AppError("VALIDATION_ERROR", e.msg) from e
    await audit(db, ctx, "fileops.reject.repair", "reject_record", rid, after=body.values)
    return to_dict(r)


class Skip(BaseModel):
    reason: str = Field(min_length=3, max_length=200)
    ids: list[str] = Field(default_factory=list)


@router.post("/rejects/{rid}/skip")
async def skip(rid: str, body: Skip, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(RejectRecord, rid)
    if r is None or r.status != "open":
        raise AppError("NOT_FOUND")
    r.status = "skipped"
    r.history_json = [*r.history_json, {"at": utcnow().isoformat(), "by": ctx.user_id, "action": "skip", "reason": body.reason}]
    await audit(db, ctx, "fileops.reject.skip", "reject_record", rid, reason=body.reason)
    return to_dict(r)


@router.post("/rejects/bulk")
async def bulk(body: Skip, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    n = 0
    for r in (await db.scalars(select(RejectRecord).where(RejectRecord.id.in_(body.ids), RejectRecord.status == "open"))).all():
        r.status = "skipped"
        r.history_json = [*r.history_json, {"at": utcnow().isoformat(), "by": ctx.user_id, "action": "bulk skip", "reason": body.reason}]
        n += 1
    await audit(db, ctx, "fileops.reject.bulk_skip", "reject_record", None, after={"count": n}, reason=body.reason)
    return {"skipped": n}


# ---- layouts --------------------------------------------------------------------------------------------------------------
@router.get("/layouts")
async def list_layouts(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Layout).order_by(Layout.code))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.get("/layouts/{code}")
async def get_layout(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    lay = await db.scalar(select(Layout).where(Layout.code == code))
    if lay is None:
        raise AppError("NOT_FOUND")
    vers = (await db.scalars(select(LayoutVersion).where(LayoutVersion.layout_id == lay.id).order_by(LayoutVersion.layout_version.desc()))).all()
    return {**to_dict(lay), "versions": [to_dict(v) for v in vers]}


class CopybookIn(BaseModel):
    code: str = Field(pattern=r"^[A-Za-z0-9\-_]{3,40}$")
    copybook: str
    encoding: str = "cp037"


@router.post("/layouts/from-copybook")
async def from_copybook(body: CopybookIn, ctx: Ctx = Depends(require_bo("bo.fileops.config"))):
    """FOPS-08: generate a layout from a pasted COBOL copybook. Review, then save through a config change."""
    try:
        return codec.copybook_to_layout(body.copybook, body.code, body.encoding)
    except Exception as e:  # noqa: BLE001
        raise AppError("VALIDATION_ERROR", f"The copybook could not be read: {e}") from e


class LayoutSave(BaseModel):
    definition: dict
    reason: str = Field(min_length=3, max_length=200)


@router.put("/layouts/{code}")
async def save_layout(code: str, body: LayoutSave, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    lay = await db.scalar(select(Layout).where(Layout.code == code))
    before = {}
    if lay:
        cur = await db.scalar(select(LayoutVersion).where(LayoutVersion.layout_id == lay.id, LayoutVersion.layout_version == lay.current_version))
        before = cur.definition_json if cur else {}
    try:
        codec.Layout.from_dict({**body.definition, "code": code})
    except (KeyError, TypeError) as e:
        raise AppError("VALIDATION_ERROR", f"The layout is not valid: {e}") from e
    ch = await cfg.propose(db, ctx, "layout", "layout", code, f"{code}: {body.reason}", before, {**body.definition, "code": code})
    return to_dict(ch)


@router.post("/layouts/{code}/test")
async def test_layout(code: str, file: UploadFile = File(...), compare_to: int | None = Form(None), ctx: Ctx = Depends(require_bo("bo.fileops.view")),
                      db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-09: parse a sample field by field with raw hex and decoded values; optionally compare against an older layout version."""
    lay = await db.scalar(select(Layout).where(Layout.code == code))
    if lay is None:
        raise AppError("NOT_FOUND")
    cur = await db.scalar(select(LayoutVersion).where(LayoutVersion.layout_id == lay.id, LayoutVersion.layout_version == lay.current_version))
    data = await file.read()

    def run(defn: dict) -> dict:
        L = codec.Layout.from_dict(defn)
        out, errs = [], []
        try:
            recs = codec.split_records(data, L)
        except codec.FieldError as e:
            return {"records": [], "errors": [{"record": 0, "message": e.msg}]}
        if L.kind == "delimited":
            recs = recs[L.header_rows:]
        for i, raw in enumerate(recs[:200], start=1):
            rd = codec.identify(raw, L)
            if rd is None:
                errs.append({"record": i, "message": "Record type not recognised.", "hex": raw[:40].hex()})
                continue
            try:
                vals = codec.parse_record(raw, L, rd)
                out.append({"record": i, "type": rd.code, "hex": raw[:80].hex(), "fields": {k: str(v) for k, v in vals.items() if k != "_type"}})
            except codec.FieldError as e:
                errs.append({"record": i, "type": rd.code, "field": e.field, "message": e.msg, "hex": raw[:80].hex()})
        return {"records": out, "errors": errs}

    res = {"current": run(cur.definition_json)}
    if compare_to:
        old = await db.scalar(select(LayoutVersion).where(LayoutVersion.layout_id == lay.id, LayoutVersion.layout_version == compare_to))
        if old:
            res["compare"] = run(old.definition_json)
    return res


# ---- boards and monitoring --------------------------------------------------------------------------------------------------------
@router.get("/today")
async def today_board(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-23: expected vs actual arrival and completion for every interface due today, grouped by partner."""
    bd = clock.today().isoformat()
    sla = {r.interface_code: r for r in (await db.scalars(select(SlaEvent).where(SlaEvent.business_date == bd))).all()}
    groups: dict[str, list] = {}
    for code, i in registry.interfaces().items():
        sc = i["schedule"]
        if sc["kind"] not in ("daily", "windows", "intraday", "weekly", "monthly"):
            continue
        if sc.get("business_days_only") and not service.is_business_day(clock.today()):
            continue
        r = sla.get(code)
        groups.setdefault(i["partner"], []).append({"id": code, "name": i["name"], "direction": i["direction"], "expected": (sc.get("times") or [None])[0] or (sc.get("window") or [None])[0],
                                                     "latest": i.get("sla", {}).get("latest"), "state": r.state if r else "Expected",
                                                     "arrived_at": r.arrived_at.isoformat() if r and r.arrived_at else None, "completed_at": r.completed_at.isoformat() if r and r.completed_at else None})
    states: dict[str, int] = {}
    for rows in groups.values():
        for x in rows:
            states[x["state"]] = states.get(x["state"], 0) + 1
    return {"business_date": bd, "partners": [{"partner": k, "items": v} for k, v in sorted(groups.items())], "summary": states}


@router.get("/calendar")
async def file_calendar(days: int = Query(30, le=60), ctx: Ctx = Depends(require_bo("bo.fileops.view"))):
    """Expected files for the next N days (business-day aware)."""
    out = []
    d0 = clock.today()
    for n in range(days):
        d = d0 + timedelta(days=n)
        bd = service.is_business_day(d)
        out.append({"date": d.isoformat(), "business_day": bd, "expected": sum(1 for i in registry.interfaces().values() if i["direction"] == "in" and i["schedule"]["kind"] != "event"
                                                                               and (bd or not i["schedule"].get("business_days_only")))})
    return {"items": out}


@router.get("/dag")
async def dag(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    return await service.dag_today(db)


@router.get("/control-totals")
async def control_totals(date_: str | None = Query(None, alias="date"), ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    d = date_ or clock.today().isoformat()
    rows = (await db.scalars(select(ControlTotal).where(ControlTotal.as_of_date == d).order_by(ControlTotal.interface_code))).all()
    return {"date": d, "items": [to_dict(r) for r in rows], "breaks": sum(1 for r in rows if not r.matched)}


@router.get("/partners")
async def partners(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    out = []
    for p in (await db.scalars(select(Partner).order_by(Partner.name))).all():
        contacts = (await db.scalars(select(PartnerContact).where(PartnerContact.partner_id == p.id))).all()
        out.append({**to_dict(p), "contacts": [to_dict(c) for c in contacts]})
    return {"items": out}


@router.get("/channels/health")
async def channel_health(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-04: last exchange, queue depth, error rate, paused state per partner."""
    out = []
    for p in (await db.scalars(select(Partner).order_by(Partner.name))).all():
        h = channels.channel(p.channel_code).health(p.code)
        total = (p.ok_count or 0) + (p.error_count or 0)
        out.append({"partner": p.code, "name": p.name, "channel": p.channel_code, "paused": p.paused, "last_ok_at": p.last_ok_at.isoformat() if p.last_ok_at else None,
                    "queue_depth": h["queue_depth"], "error_rate": round((p.error_count or 0) / total, 3) if total else 0.0})
    return {"items": out}


@router.post("/channels/{partner}/test")
async def test_connection(partner: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    p = await db.scalar(select(Partner).where(Partner.code == partner))
    if p is None:
        raise AppError("NOT_FOUND")
    h = channels.channel(p.channel_code).health(p.code)
    return {"ok": True, "channel": p.channel_code, "folders": h["folders"]}


class Sandbox(BaseModel):
    interface: str


@router.post("/sandbox-run")
async def sandbox(interface: str = Form(...), file: UploadFile = File(...), ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-30: full pipeline against an uploaded file, nothing written to domain tables."""
    if interface not in registry.interfaces():
        raise AppError("NOT_FOUND")
    data = await file.read()
    run = await pipeline.process_file(db, interface, file.filename or "upload", data, trigger="sandbox", sandbox=True, requested_by=ctx.user_id)
    steps = (await db.scalars(select(JobStepRun).where(JobStepRun.run_id == run.id).order_by(JobStepRun.seq))).all()
    return {**to_dict(run), "steps": [{"stage": x.stage, "status": x.status, "detail": x.detail_json} for x in steps]}


class Drop(BaseModel):
    interface: str
    variant: str = "good"
    process: bool = True
    accounts: int = 25
    company_id: str | None = None


@router.post("/sim/drop")
async def sim_drop(body: Drop, ctx: Ctx = Depends(require_bo("bo.dev.simulator")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-03: drop a simulated file (good or deliberately broken) and optionally process it."""
    if body.interface not in registry.interfaces() or body.variant not in sim.VARIANTS:
        raise AppError("VALIDATION_ERROR", f"Variant must be one of {', '.join(sim.VARIANTS)}.")
    path = await sim.drop_file(db, body.interface, body.variant, accounts=body.accounts, company_id=body.company_id)
    runs = await service.poll_interface(db, body.interface, trigger="manual", user_id=ctx.user_id) if body.process else []
    return {"file": path.name, "runs": [to_dict(r) for r in runs]}


@router.get("/notices")
async def notices(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(StaffNotice).order_by(StaffNotice.created_at.desc()).limit(100))).all()
    return {"items": [to_dict(r) for r in rows]}


@router.get("/tibco/messages")
async def tibco(destination: str | None = None, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(TibcoMessage).order_by(TibcoMessage.created_at.desc()).limit(200)
    if destination:
        q = q.where(TibcoMessage.destination == destination)
    return {"items": [to_dict(r) for r in (await db.scalars(q)).all()]}


@router.post("/tibco/consume")
async def tibco_consume(ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """In-process subscriber: reads waiting messages and acks them, exercising the ack path."""
    seen = channels.tibco_consume()
    names = {x["name"] for x in seen}
    for m in (await db.scalars(select(TibcoMessage).where(TibcoMessage.delivery_status == "sent"))).all():
        if m.payload_path and m.payload_path.split("\\")[-1].split("/")[-1] in names:
            m.delivery_status = "acked"
    return {"consumed": len(seen)}


# ---- config governance ---------------------------------------------------------------------------------------------------------------
@cc_router.get("/config-changes")
async def list_changes(status: str | None = None, area: str | None = None, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    q = select(ConfigChange).order_by(ConfigChange.created_at.desc()).limit(200)
    if status:
        q = q.where(ConfigChange.status == status)
    if area:
        q = q.where(ConfigChange.area == area)
    return {"items": [to_dict(r) for r in (await db.scalars(q)).all()]}


class Decide(BaseModel):
    reason: str | None = None


@cc_router.post("/config-changes/{cid}/approve")
async def approve(cid: str, body: Decide, ctx: Ctx = Depends(require_bo("bo.fileops.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await db.get(ConfigChange, cid)
    if ch is None:
        raise AppError("NOT_FOUND")
    return to_dict(await cfg.decide(db, ctx, ch, True, body.reason))


@cc_router.post("/config-changes/{cid}/reject")
async def reject(cid: str, body: Decide, ctx: Ctx = Depends(require_bo("bo.fileops.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await db.get(ConfigChange, cid)
    if ch is None:
        raise AppError("NOT_FOUND")
    return to_dict(await cfg.decide(db, ctx, ch, False, body.reason))


@cc_router.post("/config-changes/{cid}/rollback")
async def rollback(cid: str, ctx: Ctx = Depends(require_bo("bo.fileops.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    ch = await db.get(ConfigChange, cid)
    if ch is None:
        raise AppError("NOT_FOUND")
    return to_dict(await cfg.rollback(db, ctx, ch))


def _sign(payload: bytes) -> str:
    return hmac.new(settings.secret_key.encode(), payload, hashlib.sha256).hexdigest()


@cc_router.post("/config-bundles/export")
async def export_bundle(ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    """FOPS-29: signed ZIP of YAML (interfaces and layouts as currently configured)."""
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in (await db.scalars(select(Interface))).all():
            z.writestr(f"interfaces/{r.code}.yaml", yaml.safe_dump(r.config_json, sort_keys=False))
            n += 1
        for lay in (await db.scalars(select(Layout))).all():
            cur = await db.scalar(select(LayoutVersion).where(LayoutVersion.layout_id == lay.id, LayoutVersion.layout_version == lay.current_version))
            z.writestr(f"layouts/{lay.code}.yaml", yaml.safe_dump(cur.definition_json if cur else {}, sort_keys=False))
            n += 1
        manifest = {"created": utcnow().isoformat(), "items": n, "by": ctx.user_id}
        z.writestr("manifest.json", json.dumps(manifest))
    body = buf.getvalue()
    sig = _sign(body)
    db.add(ConfigBundle(id=uuid7(), name=f"bundle-{clock.today()}", direction="export", signature=sig, item_count=n, status="created", created_by=ctx.user_id))
    await audit(db, ctx, "fileops.bundle.export", "config_bundle", None, after={"items": n})
    return Response(body, media_type="application/zip", headers={"X-Bundle-Signature": sig, "Content-Disposition": 'attachment; filename="config-bundle.zip"'})


@cc_router.post("/config-bundles/import")
async def import_bundle(file: UploadFile = File(...), signature: str = Form(...), preview: bool = Form(True), ctx: Ctx = Depends(require_bo("bo.fileops.config")),
                        db: AsyncSession = Depends(get_db, scope="function")):
    data = await file.read()
    if not hmac.compare_digest(_sign(data), signature):
        raise AppError("VALIDATION_ERROR", "The bundle signature does not match, so it was not imported.")
    diffs = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for nm in z.namelist():
            if not nm.startswith("interfaces/"):
                continue
            new = yaml.safe_load(z.read(nm))
            row = await db.scalar(select(Interface).where(Interface.code == new["id"]))
            if row and row.config_json != new:
                diffs.append({"interface": new["id"], "changes": cfg.diff(row.config_json, new)})
                if not preview:
                    await cfg.propose(db, ctx, "interface", "interface", new["id"], f"{new['id']}: imported from bundle", row.config_json, new)
    return {"preview": preview, "interfaces_changed": len(diffs), "diffs": diffs[:50]}


_ = func
