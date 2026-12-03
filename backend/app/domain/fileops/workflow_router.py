"""SAM file workflows API: connections (SFTP/FTP servers, TIBCO mailboxes), workflows, test runs and run history. Bank staff only.
Drafts are saved directly; anything that changes a live workflow or a connection goes through maker-checker (FOPS-29) and is approved on the FileOps changes list."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.db import get_db
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.core.http import to_dict
from app.fileops import registry, workflows as wf_engine
from app.models.fileops import FileEndpoint, FileWorkflow, WorkflowRun
from app.sam import config as cfg

router = APIRouter(prefix="/fileops", tags=["fileops-workflows"])

TEMPLATES = [
    {"id": "import", "name": "Import from a server and load", "help": "Pick up files from an SFTP or FTP folder, validate them and load them through an interface.",
     "definition": {"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["06:00"], "business_days_only": True}}, "source": {"type": "endpoint", "endpoint": "", "pattern": "*"},
                    "steps": [{"type": "decrypt"}, {"type": "process", "interface": ""}, {"type": "notify", "team": "FileOps", "on": "failure"}]}},
    {"id": "send", "name": "Build a file and send it to a mailbox", "help": "Extract data from the portal on a schedule and put the file in a TIBCO mailbox or on a server.",
     "definition": {"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["22:00"], "business_days_only": True}}, "source": {"type": "extract", "extract": "sample"},
                    "steps": [{"type": "send", "endpoint": "", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}},
    {"id": "relay", "name": "Relay a file from one place to another", "help": "Move any file that arrives on one connection to another, renamed on the way.",
     "definition": {"trigger": {"kind": "file_arrival"}, "source": {"type": "endpoint", "endpoint": "", "pattern": "*"},
                    "steps": [{"type": "rename", "pattern": "{stem}_{yyyymmdd}.{ext}"}, {"type": "send", "endpoint": "", "destination": "", "name": "{name}"}]}},
]


# ---- reference data for the designer -----------------------------------------------------------------------------------------------------------
@router.get("/workflow-meta")
async def meta(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    eps = (await db.scalars(select(FileEndpoint).order_by(FileEndpoint.code))).all()
    return {"kinds": [{"kind": k, **{x: v for x, v in d.items()}} for k, d in wf_engine.KINDS.items()], "step_types": [{"type": k, **v} for k, v in wf_engine.STEP_TYPES.items()],
            "extracts": [{"code": k, "label": v["label"], "help": v["help"]} for k, v in wf_engine.EXTRACTS.items()], "schedule_kinds": list(wf_engine.SCHEDULE_KINDS), "triggers": list(wf_engine.TRIGGERS),
            "tokens": list(wf_engine.TOKENS), "templates": TEMPLATES,
            "interfaces": [{"id": i["id"], "name": i["name"], "partner": i["partner"], "format": i["format"]} for i in registry.interfaces().values() if i["direction"] in ("in", "both")],
            "endpoints": [{"code": e.code, "name": e.name, "kind": e.kind, "direction": e.direction, "status": e.status} for e in eps]}


# ---- connections -----------------------------------------------------------------------------------------------------------------------------------
class EndpointIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9][A-Z0-9_-]{1,30}$")
    name: str = Field(min_length=2, max_length=120)
    kind: str = Field(pattern="^(sftp|ftp|tibco_mailbox|local|http)$")
    direction: str = Field(default="both", pattern="^(in|out|both)$")
    host: str | None = Field(default=None, max_length=160)
    port: int | None = Field(default=None, ge=1, le=65535)
    remote_path: str = Field(default="/", min_length=1, max_length=200)
    username: str | None = Field(default=None, max_length=80)
    secret_ref: str | None = Field(default=None, max_length=120, description="The name of the stored secret, never its value")
    timeout_s: int = Field(default=30, ge=1, le=300)
    retries: int = Field(default=2, ge=0, le=10)
    retry_delay_s: int = Field(default=60, ge=0, le=3600)
    status: str = Field(default="active", pattern="^(active|disabled)$")
    owner_team: str = Field(default="FileOps", max_length=40)
    reason: str = Field(min_length=3, max_length=300)


def _ep_view(e: FileEndpoint, waiting: int | None = None) -> dict:
    return {"code": e.code, "name": e.name, "kind": e.kind, "kind_label": wf_engine.KINDS[e.kind]["label"], "direction": e.direction, "host": e.host, "port": e.port, "remote_path": e.remote_path,
            "username": e.username, "secret_ref": e.secret_ref, "secret_rotated_at": e.secret_rotated_at, "timeout_s": e.timeout_s, "retries": e.retries, "retry_delay_s": e.retry_delay_s,
            "status": e.status, "owner_team": e.owner_team, "simulate": (e.options_json or {}).get("simulate", "ok"), "fail_next": (e.options_json or {}).get("fail_next", 0),
            "last_test_at": e.last_test_at, "last_test_ok": e.last_test_ok, "last_test_detail": e.last_test_detail, "waiting": waiting}


def _ep_problems(b: EndpointIn) -> None:
    k = wf_engine.KINDS[b.kind]
    if b.kind in ("sftp", "ftp") and not b.host:
        raise AppError("VALIDATION_ERROR", "Enter the server's host name.", {"fields": [{"field": "host", "message": "Required"}]})
    if b.direction in ("in", "both") and not k["in"]:
        raise AppError("VALIDATION_ERROR", f"{k['label']} connections can only send files. Set the direction to Send.")
    if b.secret_ref and re.search(r"\s", b.secret_ref):
        raise AppError("VALIDATION_ERROR", "Enter the name of the secret, not the secret itself. It cannot contain spaces.")


@router.get("/endpoints")
async def endpoints(ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(FileEndpoint).order_by(FileEndpoint.code))).all()
    return {"items": [_ep_view(e, len(wf_engine.list_files(e, "inbound"))) for e in rows]}


@router.post("/endpoints")
async def endpoint_create(body: EndpointIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    _ep_problems(body)
    if await db.scalar(select(FileEndpoint.id).where(FileEndpoint.code == body.code)):
        raise AppError("CONFLICT", f"A connection with the code {body.code} already exists.")
    new = body.model_dump(exclude={"reason", "code"})
    ch = await cfg.propose(db, ctx, "endpoint", "endpoint", body.code, f"New connection {body.code}: {body.reason}", {}, new)
    return to_dict(ch)


@router.put("/endpoints/{code}")
async def endpoint_change(code: str, body: EndpointIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    _ep_problems(body)
    e = await db.scalar(select(FileEndpoint).where(FileEndpoint.code == code))
    if e is None:
        raise AppError("NOT_FOUND", "Connection not found.")
    old = {k: v for k, v in _ep_view(e).items() if k in ("name", "kind", "direction", "host", "port", "remote_path", "username", "secret_ref", "timeout_s", "retries", "retry_delay_s", "status", "owner_team")}
    new = body.model_dump(exclude={"reason", "code"})
    if old == new:
        raise AppError("VALIDATION_ERROR", "Nothing has changed.")
    ch = await cfg.propose(db, ctx, "endpoint", "endpoint", code, f"{code}: {body.reason}", old, new)
    return to_dict(ch)


async def _ep(db: AsyncSession, code: str) -> FileEndpoint:
    e = await db.scalar(select(FileEndpoint).where(FileEndpoint.code == code))
    if e is None:
        raise AppError("NOT_FOUND", "Connection not found.")
    return e


@router.post("/endpoints/{code}/test")
async def endpoint_test(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    e = await _ep(db, code)
    r = wf_engine.test_connection(e)
    await audit(db, ctx, "fileops.endpoint.test", "endpoint", code, after={"ok": r["ok"]})
    return r


class SimulateIn(BaseModel):
    simulate: str = Field(default="ok", pattern="^(ok|unreachable|auth_failed)$")
    fail_next: int = Field(default=0, ge=0, le=10)


@router.post("/endpoints/{code}/simulate")
async def endpoint_simulate(code: str, body: SimulateIn, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Demo switch, not a configuration change: makes the simulated server unreachable, refuse the sign-in, or drop the next N sends. Lets you watch retries and failures."""
    e = await _ep(db, code)
    e.options_json = {"simulate": body.simulate, "fail_next": body.fail_next}
    await audit(db, ctx, "fileops.endpoint.simulate", "endpoint", code, after=body.model_dump())
    return _ep_view(e)


@router.get("/endpoints/{code}/files")
async def endpoint_files(code: str, folder: str = Query("inbound", pattern="^(inbound|outbound|archive|error|test_outbound)$"), ctx: Ctx = Depends(require_bo("bo.fileops.view")),
                         db: AsyncSession = Depends(get_db, scope="function")):
    e = await _ep(db, code)
    out = []
    for f in wf_engine.list_files(e, folder)[-100:]:
        st = f.stat()
        out.append({"name": f.name, "size": st.st_size, "modified": st.st_mtime})
    return {"folder": folder, "items": out}


@router.post("/endpoints/{code}/drop")
async def endpoint_drop(code: str, file: UploadFile | None = File(default=None), text: str | None = Form(default=None), name: str | None = Form(default=None),
                        ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Plays the part of the partner: puts a file in the connection's incoming folder so a workflow has something to pick up."""
    e = await _ep(db, code)
    if file is not None:
        data, fname = await file.read(), (name or file.filename or "upload.txt")
    elif text is not None:
        data, fname = text.encode(), (name or "SAMPLE.txt")
    else:
        raise AppError("VALIDATION_ERROR", "Choose a file or type some text.")
    if len(data) > 5_000_000:
        raise AppError("VALIDATION_ERROR", "The file is too large for the demo (5 MB limit).")
    p = wf_engine.drop_file(e, fname, data)
    await audit(db, ctx, "fileops.endpoint.drop", "endpoint", code, after={"name": p.name, "size": len(data)})
    return {"name": p.name, "size": len(data)}


# ---- workflows ------------------------------------------------------------------------------------------------------------------------------------------
class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=400)
    owner_team: str = Field(default="FileOps", max_length=40)
    definition: dict
    reason: str | None = Field(default=None, max_length=300)


def _view(w: FileWorkflow, full: bool = False) -> dict:
    d = (w.definition_json or {})
    sched = (d.get("trigger") or {}).get("schedule") if (d.get("trigger") or {}).get("kind") == "schedule" else None
    out = {"code": w.code, "name": w.name, "description": w.description, "owner_team": w.owner_team, "status": w.status, "version": w.version, "last_run_at": w.last_run_at, "last_status": w.last_status,
           "trigger": (d.get("trigger") or {}).get("kind"), "source": d.get("source"), "steps": [s.get("type") for s in d.get("steps", [])], "next_runs": wf_engine.next_runs(sched, 3) if sched and w.status == "active" else []}
    if full:
        out.update(definition=d, history=w.history_json or [], next_runs=wf_engine.next_runs(sched, 5) if sched else [])
    return out


async def _wf(db: AsyncSession, code: str) -> FileWorkflow:
    w = await db.scalar(select(FileWorkflow).where(FileWorkflow.code == code))
    if w is None:
        raise AppError("NOT_FOUND", "Workflow not found.")
    return w


@router.get("/workflows")
async def workflows_list(status: str | None = None, q: str | None = None, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(FileWorkflow).order_by(FileWorkflow.code)
    if status:
        stmt = stmt.where(FileWorkflow.status == status)
    rows = [w for w in (await db.scalars(stmt)).all() if not q or q.lower() in f"{w.code} {w.name}".lower()]
    return {"items": [_view(w) for w in rows]}


@router.get("/workflows/{code}")
async def workflow_one(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    runs = (await db.scalars(select(WorkflowRun).where(WorkflowRun.workflow_code == code).order_by(WorkflowRun.started_at.desc()).limit(10))).all()
    return {**_view(w, True), "validation": await wf_engine.validate(db, w.name, w.definition_json or {}), "recent_runs": [_run_view(r) for r in runs]}


class CheckIn(BaseModel):
    name: str = ""
    definition: dict


@router.post("/workflows/check")
async def workflow_check(body: CheckIn, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    """Checks a workflow while it is being designed and shows when it would next run. Saves nothing."""
    v = await wf_engine.validate(db, body.name, body.definition)
    t = body.definition.get("trigger") or {}
    return {**v, "next_runs": wf_engine.next_runs(t.get("schedule") or {}, 5) if t.get("kind") == "schedule" and not v["problems"] else []}


@router.post("/workflows")
async def workflow_create(body: WorkflowIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    """Saves a draft. A draft never runs for real; it can be tested as often as you like."""
    n = (await db.scalar(select(func.count()).select_from(FileWorkflow))) or 0
    code = f"WF-{n + 1:03d}"
    while await db.scalar(select(FileWorkflow.id).where(FileWorkflow.code == code)):
        n += 1
        code = f"WF-{n + 1:03d}"
    w = FileWorkflow(code=code, name=body.name.strip(), description=body.description, owner_team=body.owner_team, status="draft", definition_json=body.definition, history_json=[], created_by=ctx.user_id)
    db.add(w)
    await db.flush()
    await audit(db, ctx, "fileops.workflow.created", "workflow", code, after={"name": w.name})
    return _view(w, True)


@router.put("/workflows/{code}")
async def workflow_update(code: str, body: WorkflowIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    if w.status == "retired":
        raise AppError("INVALID_TRANSITION", "A retired workflow cannot be changed.")
    if w.status == "draft":
        w.name, w.description, w.owner_team, w.definition_json = body.name.strip(), body.description, body.owner_team, body.definition
        await audit(db, ctx, "fileops.workflow.updated", "workflow", code)
        return {"saved": True, "workflow": _view(w, True)}
    v = await wf_engine.validate(db, body.name, body.definition)
    if v["problems"]:
        raise AppError("VALIDATION_ERROR", v["problems"][0], {"problems": v["problems"]})
    if not (body.reason or "").strip():
        raise AppError("VALIDATION_ERROR", "Say why you are changing a live workflow.", {"fields": [{"field": "reason", "message": "Required"}]})
    before = {"name": w.name, "description": w.description, "owner_team": w.owner_team, "status": w.status, "definition": w.definition_json}
    after = {"name": body.name.strip(), "description": body.description, "owner_team": body.owner_team, "status": w.status, "definition": body.definition}
    if before == after:
        raise AppError("VALIDATION_ERROR", "Nothing has changed.")
    ch = await cfg.propose(db, ctx, "workflow", "workflow", code, f"{code}: {body.reason}", before, after)
    return {"saved": False, "change": to_dict(ch)}


class ActivateIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/workflows/{code}/activate")
async def workflow_activate(code: str, body: ActivateIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    """Sends a draft (or paused or retired workflow) for approval. It starts running once a second person approves."""
    w = await _wf(db, code)
    if w.status == "active":
        raise AppError("INVALID_TRANSITION", "This workflow is already live.")
    v = await wf_engine.validate(db, w.name, w.definition_json or {})
    if v["problems"]:
        raise AppError("VALIDATION_ERROR", v["problems"][0], {"problems": v["problems"]})
    before = {} if w.status == "draft" else {"name": w.name, "description": w.description, "owner_team": w.owner_team, "status": w.status, "definition": w.definition_json}
    after = {"name": w.name, "description": w.description, "owner_team": w.owner_team, "status": "active", "definition": w.definition_json}
    ch = await cfg.propose(db, ctx, "workflow", "workflow", code, f"Make {code} live: {body.reason}", before, after)
    return to_dict(ch)


@router.post("/workflows/{code}/retire")
async def workflow_retire(code: str, body: ActivateIn, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    if w.status in ("retired", "draft"):
        raise AppError("INVALID_TRANSITION", "Only a live or paused workflow can be retired. Delete the draft instead." if w.status == "draft" else "This workflow is already retired.")
    before = {"name": w.name, "description": w.description, "owner_team": w.owner_team, "status": w.status, "definition": w.definition_json}
    ch = await cfg.propose(db, ctx, "workflow", "workflow", code, f"Retire {code}: {body.reason}", before, {**before, "status": "retired"})
    return to_dict(ch)


@router.delete("/workflows/{code}")
async def workflow_delete(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.config")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    if w.status != "draft":
        raise AppError("INVALID_TRANSITION", "Only a draft can be deleted. Retire a live workflow instead.")
    await db.delete(w)
    await audit(db, ctx, "fileops.workflow.deleted", "workflow", code)
    return {"deleted": True}


@router.post("/workflows/{code}/pause")
async def workflow_pause(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    if w.status != "active":
        raise AppError("INVALID_TRANSITION", "Only a live workflow can be paused.")
    w.status = "paused"
    await audit(db, ctx, "fileops.workflow.paused", "workflow", code)
    return _view(w)


@router.post("/workflows/{code}/resume")
async def workflow_resume(code: str, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    w = await _wf(db, code)
    if w.status != "paused":
        raise AppError("INVALID_TRANSITION", "Only a paused workflow can be resumed.")
    v = await wf_engine.validate(db, w.name, w.definition_json or {})
    if v["problems"]:
        raise AppError("VALIDATION_ERROR", v["problems"][0], {"problems": v["problems"]})
    w.status = "active"
    await audit(db, ctx, "fileops.workflow.resumed", "workflow", code)
    return _view(w)


class RunIn(BaseModel):
    test: bool = True


@router.post("/workflows/{code}/run")
async def workflow_run(code: str, body: RunIn, ctx: Ctx = Depends(require_bo("bo.fileops.operate")), db: AsyncSession = Depends(get_db, scope="function")):
    """Runs the workflow now. A test run does every step but loads nothing, marks nothing as sent and puts output in the connection's test folder."""
    w = await _wf(db, code)
    if w.status == "retired":
        raise AppError("INVALID_TRANSITION", "A retired workflow cannot run.")
    if w.status == "draft" and not body.test:
        raise AppError("INVALID_TRANSITION", "A draft can only be tested. Make it live first.")
    r = await wf_engine.run(db, w, trigger="manual", test=body.test, user_id=ctx.user_id)
    await audit(db, ctx, "fileops.workflow.run", "workflow", code, after={"test": body.test, "status": r.status})
    return _run_view(r, True)


def _run_view(r: WorkflowRun, full: bool = False) -> dict:
    d = {"id": r.id, "workflow_code": r.workflow_code, "workflow_version": r.workflow_version, "trigger": r.trigger, "test": r.test, "status": r.status, "started_at": r.started_at, "ended_at": r.ended_at,
         "counts": r.counts_json, "error": r.error, "attempt": r.attempt}
    if full:
        d.update(files=r.files_json, steps=r.steps_json)
    return d


@router.get("/workflow-runs")
async def runs_list(workflow: str | None = None, status: str | None = None, limit: int = Query(50, le=200), ctx: Ctx = Depends(require_bo("bo.fileops.view")),
                    db: AsyncSession = Depends(get_db, scope="function")):
    stmt = select(WorkflowRun).order_by(WorkflowRun.started_at.desc()).limit(limit)
    if workflow:
        stmt = stmt.where(WorkflowRun.workflow_code == workflow)
    if status:
        stmt = stmt.where(WorkflowRun.status == status)
    return {"items": [_run_view(r) for r in (await db.scalars(stmt)).all()]}


@router.get("/workflow-runs/{rid}")
async def run_one(rid: str, ctx: Ctx = Depends(require_bo("bo.fileops.view")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(WorkflowRun, rid)
    if r is None:
        raise AppError("NOT_FOUND", "Run not found.")
    return _run_view(r, True)
