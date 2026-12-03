"""File workflows: set up, schedule and run file processing without code. A workflow says where a file comes from (an SFTP/FTP server folder, a TIBCO mailbox, or a data extract),
what is done to it (decrypt, validate and load through an interface, rename, send, notify) and when it runs. Everything is simulated behind folders (FOPS-01..04), so a real
adapter can replace the folder code in `Endpoint` without touching workflows.

Changes to workflows and connections are maker-checker (FOPS-29). A test run goes through the same steps but loads nothing and sends to a test folder (FOPS-30, FOPS-32)."""
from __future__ import annotations

import fnmatch
import hashlib
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.fileops import channels, pipeline, registry
from app.fileops.notify import notify_staff
from app.models.fileops import ConfigChange, FileEndpoint, FileWorkflow, WorkflowRun
from app.sam.config import applier

log = logging.getLogger("etreasury.fileops.workflows")

KINDS = {
    "sftp": {"label": "SFTP server", "in": True, "out": True, "default_port": 22, "remote": "Folder on the server"},
    "ftp": {"label": "FTP server", "in": True, "out": True, "default_port": 21, "remote": "Folder on the server"},
    "tibco_mailbox": {"label": "TIBCO mailbox", "in": True, "out": True, "default_port": None, "remote": "Mailbox or queue name"},
    "local": {"label": "Local folder", "in": True, "out": True, "default_port": None, "remote": "Folder name"},
    "http": {"label": "HTTP endpoint", "in": False, "out": True, "default_port": 443, "remote": "Path"},
}
SIMULATE = ("ok", "unreachable", "auth_failed")
SCHEDULE_KINDS = ("daily", "weekly", "monthly", "intraday")
TRIGGERS = ("manual", "schedule", "file_arrival", "after")
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,30}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
TOKENS = ("{name}", "{stem}", "{ext}", "{yyyymmdd}", "{yymmdd}", "{hhmmss}", "{seq}")


class StepError(Exception):
    def __init__(self, msg: str, detail: dict | None = None) -> None:
        super().__init__(msg)
        self.msg, self.detail = msg, detail or {}


# ---- named data extracts a workflow can start from ---------------------------------------------------------------------------
EXTRACTS: dict[str, dict] = {}


def extract(code: str, label: str, help_text: str):  # noqa: ANN201
    """Register a source that builds a file from portal data. `fn(s, params, dry)` returns (file name, bytes, record count). With dry=True it must change nothing."""
    def deco(fn: Callable[..., Awaitable[tuple[str, bytes, int]]]):  # noqa: ANN202
        EXTRACTS[code] = {"label": label, "help": help_text, "fn": fn}
        return fn
    return deco


@extract("ach_payments", "ACH payments ready to send (NACHA)", "Approved ACH payments, as a NACHA file.")
async def _x_ach_payments(s: AsyncSession, params: dict, dry: bool) -> tuple[str, bytes, int]:
    from app.fileops import service
    name, data, n, _total = await service._extract_nacha(s, params)
    return name, data, n


@extract("ach_rules", "ACH authorization rules for PEP+", "Approved ACH rules waiting to go to PEP+ (FI-037).")
async def _x_ach_rules(s: AsyncSession, params: dict, dry: bool) -> tuple[str, bytes, int]:
    from app.fileops import service
    name, data, n, _total = await service._extract_ach_rules(s, registry.interfaces()["FI-037"], dry=dry)
    return name, data, n


@extract("pp_decisions", "Positive pay decisions (today)", "Check decisions made today, in the decision file layout (FI-068).")
async def _x_pp_decisions(s: AsyncSession, params: dict, dry: bool) -> tuple[str, bytes, int]:
    from app.fileops import service
    name, data, n, _total = await service._extract_decisions(s)
    return name, data, n


@extract("sample", "Sample text file", "A small text file, for trying out a workflow end to end.")
async def _x_sample(s: AsyncSession, params: dict, dry: bool) -> tuple[str, bytes, int]:
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    lines = [f"SAMPLE {stamp}", *[f"ROW {i:04d}" for i in range(1, 6)], "END 0005"]
    return f"SAMPLE_{stamp}.txt", ("\n".join(lines) + "\n").encode(), 5


# ---- step catalogue (also drives the designer in the portal) --------------------------------------------------------------------------
def _register_feeds() -> None:
    """FOPS-36: every feed in the catalogue is an extract a workflow can use, so XAA and Diamond need no code once their formats are agreed."""
    from app.fileops import feeds
    for code, f in feeds.catalogue().items():
        async def _fn(s: AsyncSession, params: dict, dry: bool, _code: str = code) -> tuple[str, bytes, int]:
            return await feeds.build(s, _code)
        EXTRACTS[f"feed:{code}"] = {"label": f"Feed: {f['name']}", "help": f"{feeds.SOURCES[f['source']]}, written in the {f['layout']} layout. {f.get('note', '')}".strip(), "fn": _fn}


_register_feeds()

STEP_TYPES: dict[str, dict] = {
    "decrypt": {"label": "Decrypt or unzip", "help": "Opens .gz, .zip and .pgp files. Other files pass through unchanged.", "needs_file": True, "params": []},
    "process": {"label": "Validate and load", "help": "Runs the file through an interface: checks the layout and totals, then loads it. Rejected records go to the repair queue.", "needs_file": True,
                "params": [{"key": "interface", "label": "Interface", "type": "interface_in"}]},
    "rename": {"label": "Rename", "help": "Changes the file name. Use {name} {stem} {ext} {yyyymmdd} {yymmdd} {hhmmss} {seq}.", "needs_file": True,
               "params": [{"key": "pattern", "label": "New file name", "type": "text", "default": "{stem}_{yyyymmdd}.{ext}"}]},
    "send": {"label": "Send", "help": "Sends the file to a server folder or a TIBCO mailbox. Failed sends are retried as set on the connection.", "needs_file": True,
             "params": [{"key": "endpoint", "label": "Send to", "type": "endpoint_out"}, {"key": "destination", "label": "Mailbox or folder (leave empty to use the connection's own)", "type": "text", "optional": True},
                        {"key": "name", "label": "File name at the destination", "type": "text", "default": "{name}", "optional": True}]},
    "notify": {"label": "Tell a team", "help": "Puts a notice on the SAM home page for a team.", "needs_file": False,
               "params": [{"key": "team", "label": "Team", "type": "text", "default": "FileOps"}, {"key": "on", "label": "When", "type": "select", "options": ["failure", "success", "always"], "default": "failure"}]},
}


@dataclass
class Item:
    name: str
    data: bytes
    path: Path | None = None
    meta: dict = field(default_factory=dict)


# ---- connections ---------------------------------------------------------------------------------------------------------------------------
def ep_dir(code: str, sub: str) -> Path:
    d = channels.root() / "endpoints" / code.lower() / sub
    d.mkdir(parents=True, exist_ok=True)
    return d


def tibco_dir(mailbox: str, sub: str = "outbound") -> Path:
    d = channels.root() / "tibco" / sub / re.sub(r"[^A-Za-z0-9._-]", "_", mailbox)
    d.mkdir(parents=True, exist_ok=True)
    return d


def inbound_folder(ep: FileEndpoint) -> Path:
    return tibco_dir(ep.remote_path, "inbound") if ep.kind == "tibco_mailbox" else ep_dir(ep.code, "inbound")


def check_reachable(ep: FileEndpoint) -> None:
    if ep.status != "active":
        raise StepError(f"The connection {ep.code} is switched off.")
    sim = (ep.options_json or {}).get("simulate", "ok")
    if sim == "unreachable":
        raise StepError(f"Could not reach {ep.host or ep.name} within {ep.timeout_s} seconds.")
    if sim == "auth_failed":
        raise StepError(f"{ep.host or ep.name} refused the sign-in. Check the secret {ep.secret_ref or '(none set)'}.")


def test_connection(ep: FileEndpoint) -> dict:
    try:
        check_reachable(ep)
        inbound_folder(ep)
        ep_dir(ep.code, "outbound")
        ok, detail = True, f"Connected to {ep.host or ep.name} in 0.2 s (simulated). Folders are ready."
    except StepError as e:
        ok, detail = False, e.msg
    ep.last_test_at, ep.last_test_ok, ep.last_test_detail = utcnow(), ok, detail[:200]
    return {"ok": ok, "detail": detail}


def list_files(ep: FileEndpoint, folder: str = "inbound", pattern: str | None = None, trigger_suffix: str | None = None) -> list[Path]:
    base = inbound_folder(ep) if folder == "inbound" else (tibco_dir(ep.remote_path, "outbound") if folder == "outbound" and ep.kind == "tibco_mailbox" else ep_dir(ep.code, folder))
    out = []
    for f in sorted(base.iterdir()):
        if not f.is_file() or f.suffix in (".ack", ".part", ".done"):
            continue
        if pattern and not fnmatch.fnmatch(f.name, pattern):
            continue
        if trigger_suffix and not f.with_name(f.name + trigger_suffix).exists():
            continue
        out.append(f)
    return out


def drop_file(ep: FileEndpoint, name: str, data: bytes) -> Path:
    """Simulates the partner putting a file on their server. Used to try a workflow without a real server."""
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120] or "file.txt"
    p = inbound_folder(ep) / safe
    p.write_bytes(data)
    return p


# ---- validation ----------------------------------------------------------------------------------------------------------------------------
def _check_schedule(sc: dict, out: list[str]) -> None:
    k = sc.get("kind")
    if k not in SCHEDULE_KINDS:
        out.append("Choose how often it runs: daily, weekly, monthly or during a time window.")
        return
    if k == "intraday":
        w = sc.get("window") or []
        if len(w) != 2 or not all(TIME_RE.match(str(x)) for x in w):
            out.append("The window needs a start and an end time, for example 08:00 and 17:00.")
        if int(sc.get("interval_min", 0) or 0) < 1:
            out.append("Set how many minutes pass between runs.")
        return
    times = sc.get("times") or []
    if not times or not all(TIME_RE.match(str(t)) for t in times):
        out.append("Enter at least one time as hours and minutes, for example 07:30.")


async def validate(s: AsyncSession, name: str, defn: dict) -> dict:
    """Plain-language problems (must fix) and warnings (can go ahead)."""
    problems: list[str] = []
    warnings: list[str] = []
    if not (name or "").strip():
        problems.append("Give the workflow a name.")
    trig = defn.get("trigger") or {}
    tk = trig.get("kind")
    if tk not in TRIGGERS:
        problems.append("Choose when it starts: on a schedule, when a file arrives, after another workflow, or only when someone runs it.")
    elif tk == "schedule":
        _check_schedule(trig.get("schedule") or {}, problems)
    elif tk == "after":
        after = trig.get("after") or []
        if not after:
            problems.append("Choose which workflow this one follows.")
        for c in after:
            if await s.scalar(select(FileWorkflow.id).where(FileWorkflow.code == c)) is None:
                problems.append(f"The workflow {c} does not exist.")
    src = defn.get("source") or {}
    steps = defn.get("steps") or []
    eps = {e.code: e for e in (await s.scalars(select(FileEndpoint))).all()}
    has_file_source = False
    if src.get("type") == "endpoint":
        ep = eps.get(src.get("endpoint"))
        if ep is None:
            problems.append("Choose the connection the file comes from.")
        else:
            has_file_source = True
            if not KINDS[ep.kind]["in"] or ep.direction == "out":
                problems.append(f"{ep.name} can only send files. It cannot be used as a source.")
            if ep.status != "active":
                warnings.append(f"{ep.name} is switched off, so the workflow will fail until it is switched on.")
        if tk == "file_arrival" and ep is None:
            problems.append("A workflow that starts when a file arrives needs a source connection.")
    elif src.get("type") == "extract":
        if src.get("extract") not in EXTRACTS:
            problems.append("Choose which data to extract.")
        if tk == "file_arrival":
            problems.append("A data extract has no files to wait for. Use a schedule or run it by hand.")
    else:
        problems.append("Choose where the file comes from: a connection or a data extract.")
    if not steps:
        problems.append("Add at least one step.")
    seen_process = seen_send = False
    ifs = registry.interfaces()
    for i, st in enumerate(steps, 1):
        t = st.get("type")
        spec = STEP_TYPES.get(t)
        if spec is None:
            problems.append(f"Step {i}: unknown step '{t}'.")
            continue
        if t == "decrypt" and seen_process:
            problems.append(f"Step {i}: decrypt must come before validate and load.")
        if t == "process":
            seen_process = True
            ifc = ifs.get(st.get("interface"))
            if ifc is None:
                problems.append(f"Step {i}: choose an interface to validate and load with.")
            elif ifc["direction"] == "out":
                problems.append(f"Step {i}: {ifc['id']} is an outgoing interface. Choose one that receives files.")
            if src.get("type") == "extract":
                problems.append(f"Step {i}: a data extract is not a file to load. Remove this step.")
        if t == "send":
            seen_send = True
            ep = eps.get(st.get("endpoint"))
            if ep is None:
                problems.append(f"Step {i}: choose where to send the file.")
            else:
                if ep.direction == "in" or not KINDS[ep.kind]["out"]:
                    problems.append(f"Step {i}: {ep.name} cannot receive files.")
                if ep.status != "active":
                    warnings.append(f"Step {i}: {ep.name} is switched off.")
            bad = [x for x in re.findall(r"\{[^}]*\}", st.get("name") or "") if x not in TOKENS]
            if bad:
                problems.append(f"Step {i}: {bad[0]} is not a known name token. Use {', '.join(TOKENS)}.")
        if t == "rename":
            bad = [x for x in re.findall(r"\{[^}]*\}", st.get("pattern") or "") if x not in TOKENS]
            if not (st.get("pattern") or "").strip():
                problems.append(f"Step {i}: enter the new file name.")
            elif bad:
                problems.append(f"Step {i}: {bad[0]} is not a known name token. Use {', '.join(TOKENS)}.")
        if t == "notify" and st.get("on", "failure") not in ("failure", "success", "always"):
            problems.append(f"Step {i}: choose when to tell the team.")
    if steps and not (seen_process or seen_send):
        problems.append("The workflow does nothing with the file. Add a validate-and-load step or a send step.")
    if src.get("type") == "extract" and not seen_send:
        problems.append("A data extract needs a send step, otherwise the file goes nowhere.")
    return {"problems": problems, "warnings": warnings}


# ---- schedule preview ------------------------------------------------------------------------------------------------------------------------
def next_runs(sched: dict, n: int = 5, start: datetime | None = None) -> list[str]:
    """The next few times a schedule fires (bank time), found by stepping minute by minute with the same rule the scheduler uses."""
    from app.fileops import service
    now = start or clock.bank_now()
    out: list[str] = []
    last = now
    t = now.replace(second=0, microsecond=0)
    for _ in range(60 * 24 * 40):
        t += timedelta(minutes=1)
        if service.slot_due(sched, t, last):
            out.append(t.strftime("%a %d %b %Y %H:%M"))
            last = t
            if len(out) >= n:
                break
    return out


# ---- running ---------------------------------------------------------------------------------------------------------------------------------
def _tokens(pattern: str, name: str, seq: int) -> str:
    stem, _, ext = name.rpartition(".")
    if not stem:
        stem, ext = name, ""
    now = clock.bank_now()
    return (pattern.replace("{name}", name).replace("{stem}", stem).replace("{ext}", ext).replace("{yyyymmdd}", now.strftime("%Y%m%d")).replace("{yymmdd}", now.strftime("%y%m%d"))
            .replace("{hhmmss}", now.strftime("%H%M%S")).replace("{seq}", f"{seq:03d}"))


async def _deliver(s: AsyncSession, ep: FileEndpoint, name: str, data: bytes, destination: str | None, wf: FileWorkflow, test: bool) -> dict:
    """One delivery with the connection's retry policy. Waiting between tries is simulated and only recorded."""
    attempts = 1 + max(0, ep.retries)
    waited = 0
    last_err = ""
    for n in range(1, attempts + 1):
        try:
            check_reachable(ep)
            opts = dict(ep.options_json or {})
            if int(opts.get("fail_next", 0) or 0) > 0:
                opts["fail_next"] = int(opts["fail_next"]) - 1
                ep.options_json = opts  # a new dict so the change is saved
                raise StepError(f"{ep.host or ep.name} dropped the connection while sending (simulated).")
            if test:
                path = ep_dir(ep.code, "test_outbound") / name
                path.write_bytes(data)
            elif ep.kind == "tibco_mailbox":
                box = destination or ep.remote_path
                path = tibco_dir(box) / name
                path.write_bytes(data)
                await channels.log_tibco(s, box, data, None, path, headers={"workflow": wf.code, "endpoint": ep.code})
            else:
                folder = ep_dir(ep.code, "outbound")
                if destination:
                    folder = folder / re.sub(r"[^A-Za-z0-9._-]", "_", destination)
                    folder.mkdir(parents=True, exist_ok=True)
                path = folder / name
                path.write_bytes(data)
            return {"path": str(path), "attempts": n, "waited_s": waited, "sha256": hashlib.sha256(data).hexdigest()[:16]}
        except StepError as e:
            last_err = e.msg
            if n < attempts:
                waited += ep.retry_delay_s
    raise StepError(f"{last_err} Tried {attempts} time{'s' if attempts != 1 else ''}.", {"attempts": attempts, "waited_s": waited})


async def _fetch(s: AsyncSession, wf: FileWorkflow, src: dict, params: dict, test: bool, log_step: Callable[..., None]) -> list[Item]:
    if src["type"] == "extract":
        spec = EXTRACTS[src["extract"]]
        name, data, n = await spec["fn"](s, params, test)
        log_step("-", 0, "extract", "ok", f"Built {name} with {n} record{'s' if n != 1 else ''} from {spec['label'].lower()}.", {"records": n, "size": len(data)})
        return [Item(name, data, None, {"records": n, "extract": src["extract"]})]
    ep = await s.scalar(select(FileEndpoint).where(FileEndpoint.code == src["endpoint"]))
    check_reachable(ep)
    files = list_files(ep, "inbound", src.get("pattern") or None, src.get("trigger_suffix") or None)
    log_step("-", 0, "fetch", "ok", f"{len(files)} file{'s' if len(files) != 1 else ''} waiting on {ep.name}" + (f" matching {src['pattern']}" if src.get("pattern") else "") + ".", {"count": len(files)})
    return [Item(f.name, f.read_bytes(), f, {"endpoint": ep.code}) for f in files]


async def _run_step(s: AsyncSession, wf: FileWorkflow, st: dict, item: Item, seq: int, test: bool, user_id: str | None, state: dict) -> tuple[str, str, dict]:
    t = st["type"]
    if t == "decrypt":
        before = item.name
        item.data, item.name = pipeline._decrypt(item.data, item.name)
        return "ok", (f"Opened {before} to {item.name}." if before != item.name else "Nothing to decrypt. The file passed through."), {}
    if t == "rename":
        before = item.name
        item.name = _tokens(st["pattern"], item.name, seq)
        return "ok", f"Renamed {before} to {item.name}.", {}
    if t == "process":
        run = await pipeline.process_file(s, st["interface"], item.name, item.data, trigger="manual" if test else "schedule", sandbox=test, requested_by=user_id, channel="local")
        c = run.counts_json or {}
        detail = {"job_run": run.id, "interface": st["interface"], "status": run.status, **c}
        word = "Test checked" if test else "Loaded"
        if run.status == "Completed":
            return "ok", f"{word} through {st['interface']}: {c.get('valid', 0)} valid, {c.get('rejected', 0)} rejected.", detail
        if run.status == "Completed with rejects":
            state["warn"] = True
            return "warn", f"{word} through {st['interface']} with {c.get('rejected', 0)} rejected record(s). They are in the repair queue.", detail
        raise StepError(f"{st['interface']} did not accept the file: {run.error or run.status}.", detail)
    if t == "send":
        ep = await s.scalar(select(FileEndpoint).where(FileEndpoint.code == st["endpoint"]))
        if ep is None:
            raise StepError("The connection to send to no longer exists.")
        out_name = _tokens(st.get("name") or "{name}", item.name, seq)
        d = await _deliver(s, ep, out_name, item.data, (st.get("destination") or "").strip() or None, wf, test)
        where = (st.get("destination") or ep.remote_path) if ep.kind == "tibco_mailbox" else ep.name
        extra = f" after {d['attempts']} tries" if d["attempts"] > 1 else ""
        item.meta["sent"] = {"to": ep.code, "name": out_name}
        return "ok", f"{'Test copy saved for' if test else 'Sent'} {out_name} to {where}{extra}.", d
    if t == "notify":
        return "ok", "", {}  # handled by the caller after the file's outcome is known
    raise StepError(f"Unknown step {t}.")


async def run(s: AsyncSession, wf: FileWorkflow, *, trigger: str = "manual", test: bool = False, user_id: str | None = None) -> WorkflowRun:
    """Runs a workflow once for every file waiting at its source (or once for a data extract). Never raises for a failed step: the failure is recorded on the run."""
    defn = wf.definition_json or {}
    r = WorkflowRun(id=uuid7(), workflow_code=wf.code, workflow_version=wf.version, trigger=trigger, test=test, status="Running", started_at=utcnow(), requested_by=user_id)
    s.add(r)
    steps_log: list[dict] = []
    files_log: list[dict] = []

    def log_step(file: str, seq: int, kind: str, status: str, detail: str, extra: dict | None = None) -> None:
        steps_log.append({"file": file, "seq": seq, "type": kind, "label": STEP_TYPES.get(kind, {}).get("label", kind.title()), "status": status, "detail": detail, "at": utcnow().isoformat(), **(extra or {})})

    verdict = await validate(s, wf.name, defn)
    if verdict["problems"]:
        r.status, r.error, r.ended_at = "Failed", verdict["problems"][0][:600], utcnow()
        log_step("-", 0, "check", "failed", verdict["problems"][0])
        r.steps_json = steps_log
        await _finish(s, wf, r, files_log)
        return r
    src = defn["source"]
    params: dict = {}
    try:
        items = await _fetch(s, wf, src, params, test, log_step)
    except StepError as e:
        log_step("-", 0, "fetch", "failed", e.msg)
        r.status, r.error, r.ended_at, r.steps_json = "Failed", e.msg[:600], utcnow(), steps_log
        await _finish(s, wf, r, files_log)
        return r
    ok_files = bad_files = warn_files = 0
    for idx, item in enumerate(items, 1):
        failed, state = None, {"warn": False}
        original = item.name
        for seq, st in enumerate(defn["steps"], 1):
            if st["type"] == "notify":
                continue
            try:
                status, detail, extra = await _run_step(s, wf, st, item, idx, test, user_id, state)
                log_step(original, seq, st["type"], status, detail, extra)
            except StepError as e:
                log_step(original, seq, st["type"], "failed", e.msg, e.detail)
                failed = e.msg
                break
            except Exception as e:  # noqa: BLE001
                log.exception("workflow step crashed")
                log_step(original, seq, st["type"], "failed", f"Unexpected error: {str(e)[:200]}")
                failed = f"Unexpected error: {str(e)[:200]}"
                break
        outcome = "failed" if failed else ("warning" if state["warn"] else "ok")
        for seq, st in enumerate(defn["steps"], 1):
            if st["type"] == "notify" and st.get("on", "failure") in ("always", "failure" if failed else "success"):
                title = f"Workflow {wf.code} {'failed' if failed else 'finished'}: {original}"
                if not test:
                    await notify_staff(s, "workflow", title, failed or wf.name, link=f"/backoffice/fileops/workflows/{wf.code}", severity="warning" if failed else "info", team=st.get("team") or "FileOps", dedupe_key=f"wf:{wf.code}:{original}:{outcome}")
                log_step(original, seq, "notify", "ok", f"{'Would tell' if test else 'Told'} {st.get('team') or 'FileOps'}.")
        if item.path is not None and not test:  # tidy up the source: archive on success, error folder on failure
            ep = await s.scalar(select(FileEndpoint).where(FileEndpoint.code == item.meta["endpoint"]))
            sub = "error" if failed else "archive"
            dest = (tibco_dir(ep.remote_path, sub) if ep.kind == "tibco_mailbox" else ep_dir(ep.code, sub)) / f"{r.id[:8]}_{original}"
            try:
                item.path.replace(dest)
            except OSError:
                pass
        if item.meta.get("extract") and not test and not failed and item.meta["extract"] == "ach_payments":
            from app.fileops import service
            await service._mark_sent(s, item.name, params)
        files_log.append({"name": original, "final_name": item.name, "size": len(item.data), "outcome": outcome, "error": failed})
        ok_files += outcome == "ok"
        bad_files += outcome == "failed"
        warn_files += outcome == "warning"
    r.counts_json = {"files": len(items), "ok": ok_files, "warnings": warn_files, "failed": bad_files}
    if not items:
        r.status = "Completed"
        log_step("-", 0, "result", "ok", "No files were waiting. Nothing to do.")
    elif bad_files == len(items):
        r.status, r.error = "Failed", (files_log[0]["error"] or "")[:600]
    elif bad_files or warn_files:
        r.status = "Completed with warnings"
        r.error = next((f["error"] for f in files_log if f["error"]), None)
    else:
        r.status = "Completed"
    r.ended_at, r.steps_json = utcnow(), steps_log
    await _finish(s, wf, r, files_log)
    return r


async def _finish(s: AsyncSession, wf: FileWorkflow, r: WorkflowRun, files_log: list[dict]) -> None:
    r.files_json = files_log
    if not r.ended_at:
        r.ended_at = utcnow()
    if not r.test:
        wf.last_run_at, wf.last_status = r.started_at, r.status
        if r.status == "Failed" and r.trigger != "manual":
            await notify_staff(s, "workflow", f"Workflow {wf.code} failed", (r.error or "")[:300], link=f"/backoffice/fileops/workflows/{wf.code}", team=wf.owner_team, dedupe_key=f"wf-run:{wf.code}")
    await s.flush()


# ---- scheduler hook ------------------------------------------------------------------------------------------------------------------------------
async def tick(s: AsyncSession) -> dict:
    """Called every minute by the FileOps tick. Starts every active workflow whose time has come, whose file has arrived or whose predecessor has finished."""
    from app.fileops import service
    now = clock.bank_now()
    ran = 0
    wfs = (await s.scalars(select(FileWorkflow).where(FileWorkflow.status == "active").order_by(FileWorkflow.code))).all()
    by_code = {w.code: w for w in wfs}
    for wf in wfs:
        t = (wf.definition_json or {}).get("trigger") or {}
        kind = t.get("kind")
        due, trig = False, "schedule"
        if kind == "schedule":
            due = service.slot_due(t.get("schedule") or {}, now, wf.last_run_at)
        elif kind == "file_arrival":
            src = (wf.definition_json or {}).get("source") or {}
            ep = await s.scalar(select(FileEndpoint).where(FileEndpoint.code == src.get("endpoint"))) if src.get("type") == "endpoint" else None
            due, trig = bool(ep and ep.status == "active" and list_files(ep, "inbound", src.get("pattern") or None, src.get("trigger_suffix") or None)), "file_arrival"
        elif kind == "after":
            prev = [by_code.get(c) or await s.scalar(select(FileWorkflow).where(FileWorkflow.code == c)) for c in t.get("after", [])]
            due = bool(prev) and all(p and p.last_run_at and (wf.last_run_at is None or p.last_run_at > wf.last_run_at) and (p.last_status or "").startswith("Completed") for p in prev)
            trig = "after"
        if due:
            await run(s, wf, trigger=trig)
            ran += 1
    return {"workflows": ran}


# ---- appliers (maker-checker) ------------------------------------------------------------------------------------------------------------------------
@applier("workflow")
async def _apply_workflow(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    row = await s.scalar(select(FileWorkflow).where(FileWorkflow.code == ch.object_key))
    new = ch.before_json if back else ch.after_json
    if back and not new:  # the workflow was created by this change: retire it
        if row is not None:
            row.status = "retired"
        return
    if row is None:
        row = FileWorkflow(id=uuid7(), code=ch.object_key, name=new["name"], description=new.get("description"), owner_team=new.get("owner_team", "FileOps"), status=new.get("status", "active"),
                           definition_json=new["definition"], history_json=[])
        s.add(row)
        return
    row.history_json = [*row.history_json, {"version": row.version, "name": row.name, "status": row.status, "definition": row.definition_json, "at": utcnow().isoformat(), "change_id": ch.id}][-20:]
    row.name, row.description, row.owner_team = new["name"], new.get("description"), new.get("owner_team", row.owner_team)
    row.status, row.definition_json = new.get("status", row.status), new["definition"]
    row.version += 1


@applier("endpoint")
async def _apply_endpoint(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    row = await s.scalar(select(FileEndpoint).where(FileEndpoint.code == ch.object_key))
    new = ch.before_json if back else ch.after_json
    if back and not new:
        if row is not None:
            row.status = "disabled"
        return
    fields = ("name", "kind", "direction", "host", "port", "remote_path", "username", "secret_ref", "timeout_s", "retries", "retry_delay_s", "status", "owner_team")
    if row is None:
        row = FileEndpoint(id=uuid7(), code=ch.object_key, name=new["name"], kind=new["kind"], options_json=new.get("options", {}))
        s.add(row)
    for f in fields:
        if f in new:
            setattr(row, f, new[f])
    if "options" in new:
        row.options_json = {**new["options"], "fail_next": (row.options_json or {}).get("fail_next", 0)}
    if new.get("secret_ref") and new.get("secret_ref") != (ch.before_json or {}).get("secret_ref"):
        row.secret_rotated_at = clock.today().isoformat()


# ---- starter data ----------------------------------------------------------------------------------------------------------------------------------------
SEED_ENDPOINTS = [
    dict(code="EP-PARTNER-SFTP", name="Partner SFTP server", kind="sftp", direction="both", host="sftp.partner.example", port=22, remote_path="/outbound/demobank", username="demobank", secret_ref="sftp/partner-key"),
    dict(code="EP-TIBCO-AA", name="TIBCO mailbox: Account Analysis", kind="tibco_mailbox", direction="out", remote_path="AA.BILLING.IN", secret_ref=None),
    dict(code="EP-TIBCO-XAA", name="TIBCO mailbox: XAA", kind="tibco_mailbox", direction="out", remote_path="XAA.FEEDS.IN", secret_ref=None),
    dict(code="EP-TIBCO-DIAMOND", name="TIBCO mailbox: Diamond", kind="tibco_mailbox", direction="out", remote_path="DIAMOND.FEEDS.IN", secret_ref=None),
    dict(code="EP-TIBCO-PEP", name="TIBCO mailbox: PEP+ files", kind="tibco_mailbox", direction="both", remote_path="PEPPLUS.ACH.OUT", secret_ref=None),
]
SEED_WORKFLOWS = [
    dict(code="WF-001", name="Nightly import from partner SFTP", description="Picks up positive pay exception files from the partner's SFTP server and loads them.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["02:00"], "business_days_only": True}},
                     "source": {"type": "endpoint", "endpoint": "EP-PARTNER-SFTP", "pattern": "FI-067*"},
                     "steps": [{"type": "decrypt"}, {"type": "process", "interface": "FI-067"}, {"type": "notify", "team": "Positive Pay Ops", "on": "failure"}]}),
    dict(code="WF-002", name="Send ACH rules to PEP+ through TIBCO", description="Builds the ACH authorization rule file and puts it in the PEP+ TIBCO mailbox every evening.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["22:00"], "business_days_only": True}},
                     "source": {"type": "extract", "extract": "ach_rules"},
                     "steps": [{"type": "send", "endpoint": "EP-TIBCO-PEP", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}),
    dict(code="WF-004", name="XAA account feed through TIBCO", description="Sample for a partner whose format is not agreed yet: builds the XAA account list in the sample layout and puts it in the XAA mailbox.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["20:00"], "business_days_only": True}}, "source": {"type": "extract", "extract": "feed:FEED-XAA-ACCOUNTS"},
                     "steps": [{"type": "send", "endpoint": "EP-TIBCO-XAA", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}),
    dict(code="WF-005", name="Diamond payments feed through TIBCO", description="Sample for a partner whose format is not agreed yet: builds today's payments in a CSV and puts it in the Diamond mailbox.", status="paused",
         definition={"trigger": {"kind": "schedule", "schedule": {"kind": "daily", "times": ["21:00"], "business_days_only": True}}, "source": {"type": "extract", "extract": "feed:FEED-DIAMOND-PAYMENTS"},
                     "steps": [{"type": "send", "endpoint": "EP-TIBCO-DIAMOND", "destination": "", "name": "{name}"}, {"type": "notify", "team": "FileOps", "on": "failure"}]}),
    dict(code="WF-003", name="Relay a file from SFTP to a TIBCO mailbox", description="Moves any file that lands on the partner SFTP server into the Account Analysis mailbox, renamed with the date.", status="paused",
         definition={"trigger": {"kind": "file_arrival"}, "source": {"type": "endpoint", "endpoint": "EP-PARTNER-SFTP", "pattern": "RELAY_*"},
                     "steps": [{"type": "rename", "pattern": "{stem}_{yyyymmdd}.{ext}"}, {"type": "send", "endpoint": "EP-TIBCO-AA", "destination": "", "name": "{name}"}]}),
]


async def seed(s: AsyncSession) -> dict:
    """Idempotent: adds the starter connections and workflows that are missing and leaves everything else alone."""
    n = {"endpoints": 0, "workflows": 0}
    have = set((await s.scalars(select(FileEndpoint.code))).all())
    for e in SEED_ENDPOINTS:
        if e["code"] not in have:
            s.add(FileEndpoint(id=uuid7(), secret_rotated_at="2026-09-01" if e.get("secret_ref") else None, options_json={"simulate": "ok", "fail_next": 0}, **e))
            n["endpoints"] += 1
    have_w = set((await s.scalars(select(FileWorkflow.code))).all())
    for w in SEED_WORKFLOWS:
        if w["code"] not in have_w:
            s.add(FileWorkflow(id=uuid7(), code=w["code"], name=w["name"], description=w["description"], status=w["status"], definition_json=w["definition"], history_json=[]))
            n["workflows"] += 1
    await s.flush()
    return n


_ = (audit, Decimal)
