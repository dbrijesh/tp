"""FileOps pipeline (SPEC_ENHANCEMENTS 5.4): inbound stages with checkpoints, restart from the failed stage, reject repair queue, control totals, load registry and reversal.

Every stage records a `job_step_run`. Domain loads run inside a savepoint, are tagged with `load_id`, and are idempotent: the same bytes are quarantined as duplicates.
Parse, validate and transform are pure and re-run in memory on restart; side effects begin at the `stage` stage.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.clock import clock
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.fileops import channels, codec, registry, testmode
from app.formats import bai2, nacha
from app.models.fileops import (ControlTotal, FileInstance, Interface, JobRun, JobStepRun, LoadRegistry, Partner, RejectRecord, SlaEvent, StagedRecord)

log = logging.getLogger("etreasury.fileops")

INBOUND_STAGES = ["pickup", "duplicate", "decrypt", "virus_scan", "parse", "structure", "control_totals", "field_validation", "transform", "stage",
                  "business_validation", "reconcile", "load", "post_process", "archive"]
SIDE_EFFECT_FROM = INBOUND_STAGES.index("duplicate")  # duplicate check writes the file instance row; parse and its siblings are replayed on restart


class StageFailure(Exception):
    def __init__(self, stage: str, msg: str):
        super().__init__(msg)
        self.stage, self.msg = stage, msg


@dataclass
class RunState:
    s: AsyncSession
    iface: dict
    run: JobRun
    name: str
    data: bytes
    sandbox: bool = False
    fi: FileInstance | None = None
    layout: codec.Layout | None = None
    records: list[dict] = field(default_factory=list)       # parsed, transformed records (canonical)
    raws: list[str] = field(default_factory=list)
    rejects: list[dict] = field(default_factory=list)       # {record_no, raw, parsed, error, field}
    control: list[dict] = field(default_factory=list)       # {name, expected, actual, matched}
    counts: dict = field(default_factory=lambda: {"read": 0, "valid": 0, "rejected": 0, "loaded": 0})
    load_id: str = field(default_factory=uuid7)
    tables: dict = field(default_factory=dict)
    undo: dict = field(default_factory=dict)
    header_id: str | None = None
    as_of: str | None = None
    meta: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


# ---- helpers --------------------------------------------------------------------------------------------------
def _decrypt(data: bytes, name: str) -> tuple[bytes, str]:
    """PGP is a stub with a no-op dev key: files named *.pgp are passed through after stripping the suffix. gzip and zip are real."""
    if name.endswith(".gz"):
        return gzip.decompress(data), name[:-3]
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            first = z.namelist()[0]
            return z.read(first), first
    if name.endswith(".pgp"):
        return data, name[:-4]
    return data, name


def _virus_scan(data: bytes) -> None:
    if b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR" in data:  # the standard antivirus test string; stub port
        raise StageFailure("virus_scan", "The file was blocked by the virus scan.")


async def _step(st: RunState, stage: str, seq: int, fn, skip: bool = False):  # noqa: ANN001
    row = JobStepRun(id=uuid7(), run_id=st.run.id, stage=stage, seq=seq, status="skipped" if skip else "running")
    st.s.add(row)
    if skip:
        row.ended_at = utcnow()
        return None
    try:
        out = await fn()
    except StageFailure as e:
        row.status, row.ended_at, row.detail_json = "failed", utcnow(), {"error": e.msg}
        raise
    except Exception as e:  # noqa: BLE001
        row.status, row.ended_at, row.detail_json = "failed", utcnow(), {"error": str(e)[:300]}
        raise StageFailure(stage, str(e)[:300]) from e
    row.status, row.ended_at = "ok", utcnow()
    return out


def _add_reject(st: RunState, no: int, raw: str | None, parsed: dict | None, err: str, fld: str | None = None) -> None:
    st.rejects.append({"record_no": no, "raw": raw, "parsed": {k: str(v) for k, v in (parsed or {}).items()}, "error": err[:400], "field": fld})


# ---- parse by format -----------------------------------------------------------------------------------------
def _parse(st: RunState) -> None:
    lay_code = st.iface["layout"]
    ld = registry.layouts()[lay_code]
    kind = ld["kind"]
    text = None
    if kind == "bai2":
        text = st.data.decode("utf-8", "replace")
        res = bai2.parse(text)
        st.meta["bai2"] = res
        st.meta["bai2_text"] = text
        for acct in res["accounts"]:
            st.raws.append(acct.account_number)
            st.records.append({"_type": "ACCT", "account": acct.account_number, "currency": acct.currency, "summary": {k: str(v) for k, v in acct.summary.items()},
                               "transactions": [{"type_code": t.type_code, "amount": str(t.amount), "funds_type": t.funds_type, "bank_ref": t.bank_ref, "customer_ref": t.customer_ref, "text": t.text} for t in acct.transactions]})
        st.counts["read"] = len(res["accounts"])
        meta = res["meta"]
        st.header_id = f"{meta.get('sender', '')}:{meta.get('date', '')}:{meta.get('time', '')}"
        if meta.get("date"):
            st.as_of = f"20{meta['date'][:2]}-{meta['date'][2:4]}-{meta['date'][4:6]}"
        return
    if kind == "nacha":
        text = st.data.decode("utf-8", "replace")
        pf = nacha.parse_file(text, allow_returns=st.iface.get("handler") == "nacha_returns")
        st.meta["nacha"] = pf
        st.meta["nacha_text"] = text
        for e in pf.entries:
            st.raws.append(e.trace)
            st.records.append({"_type": "ENTRY", "trace": e.trace, "amount_cents": e.amount_cents, "transaction_code": e.transaction_code, "account_number": e.account_number,
                               "rdfi": e.rdfi_routing, "name": e.individual_name, "company_id": e.company_id, "sec": e.sec_code, "addenda": e.addenda, "row": e.row, "errors": e.errors})
        st.counts["read"] = len(pf.entries)
        first = text.splitlines()[0] if text else ""
        st.header_id = (first[23:34] if len(first) >= 34 else "") or None
        return
    if kind in ("xml", "json", "swift"):
        raw = st.data.decode("utf-8", "replace")
        if kind == "xml":
            from lxml import etree
            try:
                root = etree.fromstring(st.data)
            except etree.XMLSyntaxError as e:
                raise StageFailure("parse", f"The XML is not well formed: {e}") from e
            st.records.append({"_type": "DOC", "root": etree.QName(root).localname, "elements": len(list(root.iter()))})
        elif kind == "json":
            import json
            try:
                doc = json.loads(raw)
            except ValueError as e:
                raise StageFailure("parse", f"The JSON is not valid: {e}") from e
            st.records.append({"_type": "DOC", "keys": sorted(doc.keys())[:20] if isinstance(doc, dict) else len(doc)})
        else:
            if ":20:" not in raw:
                raise StageFailure("parse", "The SWIFT message has no :20: reference.")
            st.records.append({"_type": "DOC", "reference": raw.split(":20:")[1].splitlines()[0]})
        st.raws.append(raw[:80])
        st.counts["read"] = 1
        return
    # field-based layouts: fixed, delimited, ebcdic
    lay = registry.get_layout(lay_code)
    assert lay is not None
    st.layout = lay
    try:
        recs = codec.split_records(st.data, lay)
    except codec.FieldError as e:
        raise StageFailure("parse", e.msg) from e
    if lay.kind == "delimited":
        recs = recs[lay.header_rows:]
    for i, raw in enumerate(recs, start=1):
        st.counts["read"] += 1
        rd = codec.identify(raw, lay)
        shown = raw.decode(lay.encoding if lay.kind == "ebcdic" else "latin-1", "replace")[:120]
        if rd is None:
            _add_reject(st, i, shown, None, "Record type not recognised.", "record")
            continue
        try:
            rec = codec.parse_record(raw, lay, rd)
        except codec.FieldError as e:
            _add_reject(st, i, shown, None, e.msg, e.field)
            continue
        rec["_no"] = i
        rec["_raw"] = shown
        st.records.append(rec)
    hdr = next((r for r in st.records if r["_type"] == "H"), None)
    if hdr:
        st.header_id = f"{hdr.get('interface', '')}:{hdr.get('file_date', '')}:{hdr.get('seq', '')}"
        st.as_of = hdr.get("file_date")


def _structure(st: RunState) -> None:
    """Record order and mandatory records."""
    if st.layout and st.layout.trailer:
        types = [r["_type"] for r in st.records]
        if not types or types[0] != "H":
            raise StageFailure("structure", "The file must start with a header record (H).")
        if types[-1] != "T":
            raise StageFailure("structure", "The file has no trailer record (T), so it may be incomplete.")
        if types.count("H") != 1 or types.count("T") != 1:
            raise StageFailure("structure", "The file has more than one header or trailer record.")
    kind = registry.layouts()[st.iface["layout"]]["kind"]
    if kind == "bai2":
        errs = st.meta["bai2"]["errors"]
        if errs and any("No account records" in e for e in errs):
            raise StageFailure("structure", errs[0])
    if kind == "nacha":
        pf = st.meta["nacha"]
        fatal = [e for e in pf.errors if "File Header" in e["message"] or "File Control" in e["message"]]
        if fatal:
            raise StageFailure("structure", fatal[0]["message"])


def _control(st: RunState) -> None:
    """Counts, hash totals, debit/credit totals. Mismatch fails the run unless the interface says warn."""
    kind = registry.layouts()[st.iface["layout"]]["kind"]
    mode = st.iface.get("pipeline", {}).get("control_totals", "fail")

    def check(name: str, expected, actual) -> None:  # noqa: ANN001
        ok = str(expected) == str(actual)
        st.control.append({"name": name, "expected": str(expected), "actual": str(actual), "matched": ok})

    if st.layout and st.layout.trailer:
        t = next((r for r in st.records if r["_type"] == "T"), None)
        details = [r for r in st.records if r["_type"] == "D"]
        if t:
            check("record_count", t.get("count"), len(details))
            if t.get("total") is not None:
                tot = sum((Decimal(str(d["amount"])) for d in details if d.get("amount") is not None), Decimal(0))
                check("amount_total", Decimal(str(t["total"])).quantize(Decimal("0.01")), tot.quantize(Decimal("0.01")))
    elif kind == "bai2":
        text: str = st.meta["bai2_text"]
        lines = [ln.rstrip("/").split(",") for ln in text.splitlines() if ln.strip()]
        n98 = next((p for p in lines if p[0] == "98"), None)
        n99 = next((p for p in lines if p[0] == "99"), None)
        t49 = sum(int(p[1]) for p in lines if p[0] == "49" and p[1].lstrip("-").isdigit())
        if n98 and len(n98) >= 4:
            check("group_control_total", n98[1], t49)
            check("account_count", n98[2], sum(1 for p in lines if p[0] == "03"))
        if n99 and len(n99) >= 4:
            check("file_control_total", n99[1], sum(int(p[1]) for p in lines if p[0] == "98" and p[1].lstrip("-").isdigit()))
            check("file_record_count", n99[3], len(lines))
        for e in st.meta["bai2"]["errors"]:
            st.control.append({"name": "account_trailer", "expected": "ok", "actual": e[:40], "matched": False})
    elif kind == "nacha":
        pf = st.meta["nacha"]
        bad = [e for e in pf.errors if "control" in e["field"] or "hash" in e["field"] or "totals" in e["field"]]
        for e in bad:
            st.control.append({"name": e["field"], "expected": "match", "actual": "mismatch", "matched": False})
        if not bad:
            st.control.append({"name": "file_control", "expected": "match", "actual": "match", "matched": True})
    broken = [c for c in st.control if not c["matched"]]
    if broken:
        msg = "; ".join(f"{c['name']}: expected {c['expected']}, found {c['actual']}" for c in broken)
        if mode == "fail":
            raise StageFailure("control_totals", f"Control totals do not match ({msg}).")
        st.warnings.append(f"Control totals differ: {msg}")


def _field_validation(st: RunState) -> None:
    kind = registry.layouts()[st.iface["layout"]]["kind"]
    if kind == "nacha":
        for r in st.records:
            for e in r.get("errors", []):
                _add_reject(st, r["row"], r["trace"], None, e["message"], e["field"])
    if kind == "bai2":
        for r in st.records:
            if not r["account"].strip():
                _add_reject(st, 0, r["account"], None, "Account number is empty.", "account")


def _transform(st: RunState) -> None:
    rejected = {x["record_no"] for x in st.rejects}
    st.records = [r for r in st.records if r.get("_no") not in rejected and r["_type"] not in ("H", "T")] if st.layout else st.records
    rej_keys = {x["raw"] for x in st.rejects if x["record_no"] == 0}
    st.records = [r for r in st.records if r.get("account") not in rej_keys]
    if st.layout is None and registry.layouts()[st.iface["layout"]]["kind"] == "nacha":
        bad = {x["record_no"] for x in st.rejects}
        st.records = [r for r in st.records if r["row"] not in bad]
    st.counts["valid"] = len(st.records)


# ---- run ---------------------------------------------------------------------------------------------------
async def process_file(s: AsyncSession, iface_code: str, name: str, data: bytes, *, trigger: str = "schedule", sandbox: bool = False, requested_by: str | None = None,
                       as_of: str | None = None, restart_from: JobRun | None = None, channel: str = "local", company_id: str | None = None,
                       source_path: str | None = None, test: bool = False) -> JobRun:
    """Run one inbound file through the pipeline. Never raises for pipeline failures: the run is recorded as Failed and returned."""
    iface = registry.interfaces()[iface_code]
    idb = await s.scalar(select(Interface).where(Interface.code == iface_code))
    if idb and idb.config_json:
        iface = {**iface, **idb.config_json}
    test_reason = "marked as a test by the sender" if test else testmode.detect(iface, name, data)
    sandbox = sandbox or bool(test_reason)  # FOPS-32: a test file never loads anything
    if iface.get("handler") == "special_report_in" and restart_from is None:  # print-image reports are split by company, not loaded through a record layout (SRP-03)
        from app.fileops import special
        return await special.ingest(s, iface_code, name, data, trigger=trigger, sandbox=sandbox, requested_by=requested_by, test_reason=test_reason)
    if restart_from is not None:
        run = restart_from
        run.status, run.error, run.ended_at, run.trigger = "Processing", None, None, "restart"
    else:
        run = JobRun(id=uuid7(), job_code=iface_code, interface_id=idb.id if idb else None, trigger=trigger, as_of_date=as_of or clock.today().isoformat(), sandbox=sandbox,
                     requested_by=requested_by, started_at=utcnow(), status="Processing", params_json={"file": name})
        s.add(run)
    st = RunState(s, iface, run, name, data, sandbox)
    st.load_id = run.load_id or st.load_id
    failed_stage = restart_from.failed_stage if restart_from else None
    resume = INBOUND_STAGES.index(failed_stage) if failed_stage in INBOUND_STAGES else 0
    seq = 0
    try:
        for i, stage in enumerate(INBOUND_STAGES):
            seq += 1
            cfg = iface.get("pipeline", {})
            skip = (stage == "duplicate" and (not cfg.get("duplicate_check", True) or sandbox or i < resume)) or \
                   (stage == "decrypt" and not cfg.get("decrypt") and not name.endswith((".gz", ".zip", ".pgp"))) or \
                   (stage == "virus_scan" and not cfg.get("virus_scan")) or \
                   (stage == "reconcile" and not cfg.get("reconcile")) or \
                   (sandbox and stage in ("load", "post_process")) or (stage in ("stage", "load", "post_process", "archive") and i < resume)
            if stage == "pickup":
                async def pick(): return None
                await _step(st, stage, seq, pick)
            elif stage == "duplicate":
                async def dup():
                    digest = hashlib.sha256(st.data).hexdigest()
                    prior = await s.scalar(select(FileInstance).where(FileInstance.sha256 == digest, FileInstance.interface_code == iface_code, FileInstance.status.in_(("loaded", "sent", "acked", "processing"))))
                    st.fi = FileInstance(id=uuid7(), interface_code=iface_code, company_id=company_id, name=name, direction="in", sha256=digest, size_bytes=len(st.data), channel=channel,
                                         received_at=utcnow(), status="processing", path=source_path)
                    s.add(st.fi)
                    run.file_instance_id = st.fi.id
                    if prior is not None and restart_from is None:  # keep the row so the quarantined copy can be inspected
                        raise StageFailure("duplicate", f"This file was already processed (same content as {prior.name}). It was quarantined.")
                await _step(st, stage, seq, dup, skip)
            elif stage == "decrypt":
                async def dec():
                    st.data, st.name = _decrypt(st.data, st.name)
                await _step(st, stage, seq, dec, skip)
            elif stage == "virus_scan":
                async def vs(): _virus_scan(st.data)
                await _step(st, stage, seq, vs, skip)
            elif stage == "parse":
                async def p(): _parse(st)
                await _step(st, stage, seq, p)
            elif stage == "structure":
                async def x(): _structure(st)
                await _step(st, stage, seq, x)
            elif stage == "control_totals":
                async def c(): _control(st)
                await _step(st, stage, seq, c)
                for ct in st.control:
                    if not sandbox:
                        s.add(ControlTotal(id=uuid7(), run_id=run.id, interface_code=iface_code, as_of_date=run.as_of_date, name=ct["name"], expected=ct["expected"], actual=ct["actual"], matched=ct["matched"]))
                run.totals_json = {"controls": st.control}
            elif stage == "field_validation":
                async def fv(): _field_validation(st)
                await _step(st, stage, seq, fv)
            elif stage == "transform":
                async def tf(): _transform(st)
                await _step(st, stage, seq, tf)
            elif stage == "stage":
                async def sg():
                    await s.execute(delete(StagedRecord).where(StagedRecord.load_id == st.load_id))
                    if not sandbox:
                        now = utcnow()
                        rows = [dict(id=uuid7(), load_id=st.load_id, record_no=n, record_type=r.get("_type"), raw=str(r.get("_raw", ""))[:400], status="valid", created_at=now, updated_at=now, version=1,
                                     parsed_json={k: (str(v) if isinstance(v, Decimal) else v) for k, v in r.items() if not k.startswith("_") or k == "_type"}) for n, r in enumerate(st.records, start=1)]
                        for i in range(0, len(rows), 5000):  # bulk insert: ORM objects for every record made big files crawl
                            await s.execute(insert(StagedRecord), rows[i:i + 5000])
                await _step(st, stage, seq, sg, skip)
            elif stage == "business_validation":
                async def bv():
                    from app.fileops import handlers
                    await handlers.validate(st)
                await _step(st, stage, seq, bv)
            elif stage == "reconcile":
                async def rc():
                    from app.fileops import handlers
                    await handlers.reconcile(st)
                await _step(st, stage, seq, rc, skip)
            elif stage == "load":
                async def ld():
                    from app.fileops import handlers
                    async with s.begin_nested():
                        await handlers.load(st)
                await _step(st, stage, seq, ld, skip)
            elif stage == "post_process":
                async def pp():
                    from app.fileops import handlers
                    await handlers.post(st)
                await _step(st, stage, seq, pp, skip)
            elif stage == "archive":
                async def ar():
                    pass
                await _step(st, stage, seq, ar, skip)
        # thresholds
        th = iface.get("thresholds", {})
        total_seen = max(st.counts["read"], 1)
        rej = len(st.rejects)
        st.counts["rejected"] = rej
        pct = 100.0 * rej / total_seen
        if rej and (rej > th.get("reject_fail_count", 10**9) or pct > th.get("reject_fail_pct", 100)):
            raise StageFailure("business_validation", f"Too many rejected records ({rej} of {total_seen}, {pct:.1f}%).")
        run.status = "Completed with rejects" if rej else "Completed"
        if st.fi:
            st.fi.status = "loaded" if not sandbox else "received"
            st.fi.header_id = st.header_id
        run.load_id = st.load_id if not sandbox else None
    except StageFailure as e:
        await _record_failure(st, e)
    except Exception as e:  # noqa: BLE001
        log.exception("fileops run failed")
        await _record_failure(st, StageFailure("unknown", str(e)[:300]))
    run.counts_json = st.counts
    run.ended_at = utcnow()
    if test_reason:  # FOPS-33: the results report goes back to the sender
        rep = testmode.results_report(iface, name, st.counts, st.rejects, test_reason, run.status, run.error)
        rep["response_file"] = testmode.write_response(rep, run.id).name
        run.params_json = {**(run.params_json or {}), "test": True, "test_reason": test_reason, "test_results": rep}
    if not sandbox:
        for rj in st.rejects:
            s.add(RejectRecord(id=uuid7(), run_id=run.id, interface_code=iface_code, record_no=rj["record_no"], raw=rj["raw"], parsed_json=rj["parsed"], error=rj["error"], field=rj["field"]))
        if run.status.startswith("Completed") and st.tables:
            s.add(LoadRegistry(id=uuid7(), load_id=st.load_id, run_id=run.id, interface_code=iface_code, tables_json=st.tables, reversible=bool(iface.get("reversible")), undo_json=st.undo))
        await _sla_update(s, iface, run)
        await _partner_health(s, iface["partner"], run.status.startswith("Completed"))
    await s.flush()
    bus.publish("fileops.run", {"run_id": run.id, "interface": iface_code, "status": run.status})
    return run


async def _record_failure(st: RunState, e: StageFailure) -> None:
    st.run.status = "Failed"
    st.run.failed_stage, st.run.error = e.stage, e.msg
    if st.fi is not None:
        st.fi.status = "quarantined" if e.stage == "duplicate" else "rejected"
    if e.stage == "duplicate":
        st.run.status = "Failed"
    if not st.sandbox:
        from app.fileops.notify import notify_staff
        await notify_staff(st.s, "fileops.run_failed", f"{st.run.job_code} failed at {e.stage.replace('_', ' ')}", e.msg[:240], f"/sam/fileops/runs/{st.run.id}", "critical",
                           dedupe_key=f"run:{st.run.id}")


async def _sla_update(s: AsyncSession, iface: dict, run: JobRun) -> None:
    today = run.as_of_date or clock.today().isoformat()
    row = await s.scalar(select(SlaEvent).where(SlaEvent.interface_code == iface["id"], SlaEvent.business_date == today))
    state = {"Completed": "Completed", "Completed with rejects": "Completed with rejects", "Failed": "Failed"}.get(run.status, "Processing")
    if row is None:
        row = SlaEvent(id=uuid7(), interface_code=iface["id"], business_date=today, state=state)
        s.add(row)
    row.state, row.run_id, row.arrived_at = state, run.id, row.arrived_at or utcnow()
    if state.startswith("Completed"):
        row.completed_at = utcnow()


async def _partner_health(s: AsyncSession, partner_code: str, ok: bool) -> None:
    p = await s.scalar(select(Partner).where(Partner.code == partner_code))
    if p:
        if ok:
            p.last_ok_at, p.ok_count = utcnow(), (p.ok_count or 0) + 1
        else:
            p.error_count = (p.error_count or 0) + 1


# ---- operator actions -------------------------------------------------------------------------------------------
async def restart_run(s: AsyncSession, run: JobRun, user_id: str | None = None) -> JobRun:
    """FOPS-11: restart from the failed stage. The original bytes come from the archived/error file."""
    if run.status != "Failed" or not run.file_instance_id:
        raise StageFailure("restart", "Only a failed run with a stored file can be restarted.")
    fi = await s.get(FileInstance, run.file_instance_id)
    if fi is None or not fi.path:
        raise StageFailure("restart", "The original file is no longer available.")
    from pathlib import Path
    data = Path(fi.path).read_bytes()
    return await process_file(s, run.job_code, fi.name, data, restart_from=run, requested_by=user_id, source_path=fi.path)


async def cancel_run(s: AsyncSession, run: JobRun) -> JobRun:
    if run.status not in ("Processing", "Expected", "Arrived"):
        raise StageFailure("cancel", "Only a run that is still processing can be cancelled.")
    run.status, run.ended_at = "Cancelled", utcnow()
    return run


async def reverse_load(s: AsyncSession, run: JobRun, ctx=None) -> dict:  # noqa: ANN001
    """FOPS-11: delete everything a load wrote (by load_id) and restore prior balances."""
    from app.fileops import handlers
    reg = await s.scalar(select(LoadRegistry).where(LoadRegistry.run_id == run.id))
    if reg is None or not reg.reversible:
        raise StageFailure("reverse", "This load cannot be reversed.")
    if reg.reversed_at is not None:
        raise StageFailure("reverse", "This load was already reversed.")
    out = await handlers.reverse(s, reg)
    reg.reversed_at = utcnow()
    run.status = "Reversed"
    await s.execute(delete(StagedRecord).where(StagedRecord.load_id == reg.load_id))
    await audit(s, ctx, "fileops.load.reversed", "load", reg.load_id, after=out)
    return out


async def repair_reject(s: AsyncSession, rej: RejectRecord, new_values: dict, user_id: str | None) -> RejectRecord:
    """FOPS-12: fix field values and reprocess the single record through the interface handler."""
    from app.fileops import handlers
    rej.history_json = [*rej.history_json, {"at": utcnow().isoformat(), "by": user_id, "action": "repair", "values": new_values}]
    rej.parsed_json = {**rej.parsed_json, **{k: str(v) for k, v in new_values.items()}}
    ok, msg = await handlers.reprocess_reject(s, rej)
    if not ok:
        raise StageFailure("repair", msg)
    rej.status = "repaired"
    return rej


def next_attempt_name(name: str) -> str:
    return re.sub(r"(\.\w+)$", r"_r\1", name)


_ = (timedelta, func)
