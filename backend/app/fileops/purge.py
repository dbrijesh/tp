"""The purge job family PJ-01..PJ-18 (replaces BJ-14). Each job has its own retention (System settings, `retention.pj_NN_days`), removes rows in small chunks so the SQLite write lock is held briefly, skips anything under a legal hold,
writes a purge log (counts per table, oldest and newest dates) and can run as a dry run that only reports. A retention of 0 means the data is never purged."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Table, and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.config import settings
from app.core.types import utcnow, uuid7
from app.models.base import Base
from app.models.fileops import LegalHold, PurgeLog
from app.sam import params

log = logging.getLogger("etreasury.purge")
CHUNK = 500       # rows per delete
MAX_CHUNKS = 40   # per table per run; a larger backlog continues on the next run
YEAR = 365


@dataclass
class Target:
    table: str
    col: str                       # the date column the retention applies to
    action: str = "delete"         # delete | files_only | scrub | mask_users
    where: list = field(default_factory=list)   # (column, op, value): op in eq, ne, notnull, null, in
    company_col: str | None = "company_id"
    account_col: str | None = None
    files_col: str | None = None   # a column holding a path relative to the data folder
    scrub: dict = field(default_factory=dict)


@dataclass
class Job:
    code: str
    name: str
    days: int
    targets: list[Target]
    custom: str | None = None
    note: str = ""


JOBS: dict[str, Job] = {j.code: j for j in [
    Job("PJ-01", "Expired sessions, refresh tokens and step-up challenges", 30, [Target("session", "expires_at", company_col=None), Target("step_up_challenge", "expires_at", company_col=None)]),
    Job("PJ-02", "Login events and device history", 2 * YEAR, [Target("login_event", "at"), Target("device", "last_seen", company_col=None)]),
    Job("PJ-03", "In-app alerts (read and archived)", 396, [Target("alert", "created_at", where=[("read_at", "notnull", None)])]),
    Job("PJ-04", "Notification delivery log and dev outbox", 396, [Target("notification_delivery", "at", company_col=None), Target("dev_outbox", "at")], note="The dev outbox is kept 30 days (retention.pj_04_outbox_days)."),
    Job("PJ-05", "Secure message attachments past expiry", 0, [], custom="attachments", note="Removed when the attachment expires, whatever the retention."),
    Job("PJ-06", "Closed secure message threads", 7 * YEAR, [Target("message_thread", "created_at", where=[("status", "eq", "closed")])]),
    Job("PJ-07", "Export job files", 7, [Target("export_job", "created_at", files_col="file_key")]),
    Job("PJ-08", "Report run output files", 90, [Target("report_run", "created_at", action="files_only", files_col="file_key", scrub={"result_json": {}})], note="Definitions and run details are kept 7 years."),
    Job("PJ-09", "Payment import files and import errors", 396, [Target("file_import", "created_at", action="files_only", files_col="file_key", scrub={"rows_json": [], "errors_json": []}),
                                                                Target("import_run", "created_at", action="scrub", scrub={"errors_json": [], "failed_text": None})], note="The import run summary is kept 7 years."),
    Job("PJ-10", "FileOps staging records and resolved reject records", 90, [Target("reject_record", "created_at", where=[("status", "ne", "open")], company_col=None)], custom="staged"),
    Job("PJ-11", "FileOps archived files and special report files", 7 * YEAR, [Target("file_instance", "received_at", action="files_only", files_col="archive_path")], custom="special_reports"),
    Job("PJ-12", "TIBCO message log", 396, [Target("tibco_message", "created_at", company_col=None)]),
    Job("PJ-13", "Agent run logs and tool call payloads", 396, [Target("agent_tool_call", "created_at", company_col=None), Target("assistant_tool_call", "created_at", company_col=None),
                                                              Target("agent_run", "created_at", action="scrub", scrub={"input_text": "", "answer": None, "context_json": {}, "result_json": {}, "sources_json": []})], note="Usage totals stay on the run for 7 years."),
    Job("PJ-14", "Balances, transactions, statements and payments", 7 * YEAR, [Target("transaction", "value_date", account_col="account_id"), Target("balance_snapshot", "as_of", company_col=None, account_col="account_id"),
                                                                                Target("statement", "period_end", account_col="account_id", files_col="file_key"), Target("payment", "value_date", where=[("status", "ne", "Draft")])]),
    Job("PJ-15", "Check image index entries", 7 * YEAR, [Target("presented_item", "presented_date", account_col="account_id")]),
    Job("PJ-16", "Draft payments never submitted", 90, [Target("payment", "created_at", where=[("status", "eq", "Draft")])]),
    Job("PJ-17", "Closed and deleted users' personal data", 7 * YEAR, [Target("user", "updated_at", action="mask_users", where=[("status", "eq", "deleted")])], note="Names and contact details are masked; the user ID stays so audit references still resolve."),
    Job("PJ-18", "Audit events", 0, [Target("audit_event", "occurred_at")], note="Never purged by default. A bank may set 10 years."),
]}
DEFAULT_DAYS = {c: j.days for c, j in JOBS.items()}


def key(code: str) -> str:
    return f"retention.pj_{code[-2:]}_days"


def retention_days(code: str) -> int:
    try:
        v = params.get(key(code))
        return int(v) if v is not None else DEFAULT_DAYS[code]
    except Exception:  # noqa: BLE001  the registry may not be loaded yet (tests, first start)
        return DEFAULT_DAYS[code]


def _tbl(name: str) -> Table:
    return Base.metadata.tables[name]


def _cut(col, days: int):  # noqa: ANN001, ANN202
    """The cut-off value in the same form the column stores: a datetime for date-time columns, an ISO date for text columns."""
    d = clock.now() - timedelta(days=days)
    if type(col.type).__name__ == "UTCDateTime":
        return d
    return d.date().isoformat() + ("T00:00:00" if getattr(col.type, "length", 0) and col.type.length > 10 else "")


def _conds(t: Table, tg: Target, cutoff, held_c: set[str], held_a: set[str]) -> list:  # noqa: ANN001
    c = [t.c[tg.col] < cutoff]
    for col, op, val in tg.where:
        cc = t.c[col]
        c.append({"eq": cc == val, "ne": cc != val, "notnull": cc.is_not(None), "null": cc.is_(None)}[op])
    return c


def _hold_cond(t: Table, tg: Target, held_c: set[str], held_a: set[str]):  # noqa: ANN001, ANN202
    parts = []
    if tg.company_col and tg.company_col in t.c and held_c:
        parts.append(or_(t.c[tg.company_col].is_(None), t.c[tg.company_col].not_in(held_c)))
    if tg.account_col and tg.account_col in t.c and held_a:
        parts.append(or_(t.c[tg.account_col].is_(None), t.c[tg.account_col].not_in(held_a)))
    return and_(*parts) if parts else None


async def holds(s: AsyncSession) -> tuple[set[str], set[str]]:
    rows = (await s.scalars(select(LegalHold).where(LegalHold.status == "active"))).all()
    return {r.company_id for r in rows if r.account_id is None}, {r.account_id for r in rows if r.account_id}


def _children(t: Table) -> list[tuple[Table, str]]:
    out = []
    for other in Base.metadata.tables.values():
        for fk in other.foreign_keys:
            if fk.column.table is t and other is not t:
                out.append((other, fk.parent.name))
    return out


async def _delete_ids(s: AsyncSession, t: Table, ids: list) -> None:
    """Delete rows and everything that points at them, children first."""
    pk = list(t.primary_key.columns)[0]
    for child, colname in _children(t):
        cpk = list(child.primary_key.columns)
        if len(cpk) == 1 and _children(child):
            cids = [r for (r,) in (await s.execute(select(cpk[0]).where(child.c[colname].in_(ids)))).all()]
            if cids:
                await _delete_ids(s, child, cids)
        else:
            await s.execute(delete(child).where(child.c[colname].in_(ids)))
    await s.execute(delete(t).where(pk.in_(ids)))


def _unlink(rel: str | None) -> None:
    if not rel:
        return
    p = Path(rel)
    p = p if p.is_absolute() else settings.data_dir / rel
    try:
        p.unlink(missing_ok=True)
    except OSError:
        log.warning("could not remove %s", p)


async def _run_target(s: AsyncSession, tg: Target, days: int, held_c: set[str], held_a: set[str], dry: bool, counts: dict, dates: list, extra_where=None) -> int:  # noqa: ANN001
    t = _tbl(tg.table)
    cutoff = _cut(t.c[tg.col], days)
    conds = _conds(t, tg, cutoff, held_c, held_a)
    hc = _hold_cond(t, tg, held_c, held_a)
    pk = list(t.primary_key.columns)[0]
    # rows that would be removed, and rows kept only because of a hold
    base = and_(*conds)
    skipped = 0
    if hc is not None:
        skipped = await s.scalar(select(func.count()).select_from(t).where(base, ~hc)) or 0
        conds.append(hc)
    where = and_(*conds)
    n = await s.scalar(select(func.count()).select_from(t).where(where)) or 0
    lo, hi = (await s.execute(select(func.min(t.c[tg.col]), func.max(t.c[tg.col])).where(where))).one()
    if lo is not None:
        dates += [str(lo), str(hi)]
    counts[tg.table] = counts.get(tg.table, 0) + n
    if dry or n == 0:
        return skipped
    done = 0
    for _ in range(MAX_CHUNKS):
        cols = [pk] + ([t.c[tg.files_col]] if tg.files_col else [])
        rows = (await s.execute(select(*cols).where(where).limit(CHUNK))).all()
        if not rows:
            break
        ids = [r[0] for r in rows]
        if tg.action == "delete":
            for r in rows:
                if tg.files_col:
                    _unlink(r[1])
            await _delete_ids(s, t, ids)
        elif tg.action == "files_only":
            for r in rows:
                _unlink(r[1])
            vals = {tg.files_col: None, **tg.scrub}
            await s.execute(update(t).where(pk.in_(ids)).values(**vals))
            where = and_(where, t.c[tg.files_col].is_not(None))  # the same rows no longer match, so the loop ends
        elif tg.action == "scrub":
            await s.execute(update(t).where(pk.in_(ids)).values(**tg.scrub))
            marker = next(iter(tg.scrub))
            where = and_(where, t.c[marker] != tg.scrub[marker]) if tg.scrub[marker] is not None else and_(where, t.c[marker].is_not(None))
        elif tg.action == "mask_users":
            await s.execute(update(t).where(pk.in_(ids)).values(display_name="Deleted user", email=None, mobile=None, security_phrase=None, password_hash=None, prefs_json={}))
            where = and_(where, t.c["display_name"] != "Deleted user")
        done += len(ids)
        await s.flush()
        await asyncio.sleep(0)  # let other requests use the database between chunks
    if done >= CHUNK * MAX_CHUNKS:
        counts["_more"] = True
    return skipped


async def _custom(s: AsyncSession, job: Job, days: int, held_c: set[str], dry: bool, counts: dict, dates: list) -> int:
    skipped = 0
    if job.custom == "staged":  # staging rows belong to loads older than the retention
        from app.models.fileops import JobRun, StagedRecord
        cutoff = _cut(JobRun.__table__.c.started_at, days)
        loads = select(JobRun.load_id).where(JobRun.load_id.is_not(None), JobRun.started_at < cutoff)
        n = await s.scalar(select(func.count()).select_from(StagedRecord).where(StagedRecord.load_id.in_(loads))) or 0
        counts["staged_record"] = n
        if n and not dry:
            for _ in range(MAX_CHUNKS):
                ids = (await s.scalars(select(StagedRecord.id).where(StagedRecord.load_id.in_(loads)).limit(CHUNK * 4))).all()
                if not ids:
                    break
                await s.execute(delete(StagedRecord).where(StagedRecord.id.in_(ids)))
                await s.flush()
    elif job.custom == "special_reports":
        from app.fileops import special
        r = await special.purge_expired(s, dry_run=dry, limit=CHUNK)
        counts["special_report"] = r.get("would_remove", r.get("removed", 0))
        skipped = r.get("skipped_legal_hold", 0)
    elif job.custom == "attachments":
        from app.models.comms import Message
        today = clock.today().isoformat()
        n = 0
        for m in (await s.scalars(select(Message).where(Message.attachments_json.is_not(None)).limit(5000))).all():
            keep, gone = [], []
            for a in (m.attachments_json or []):
                (gone if a.get("expires_at") and str(a["expires_at"])[:10] < today and m.company_id not in held_c else keep).append(a)
            if gone:
                n += len(gone)
                if not dry:
                    for a in gone:
                        _unlink(a.get("file_key"))
                    m.attachments_json = keep
        counts["message_attachment"] = n
    return skipped


async def run(s: AsyncSession, code: str, *, dry_run: bool = True, user_id: str | None = None, trigger: str = "manual") -> PurgeLog:
    job = JOBS[code]
    days = retention_days(code)
    log_row = PurgeLog(id=uuid7(), job_code=code, dry_run=dry_run, retention_days=days, status="Completed", run_by=user_id, trigger=trigger)
    s.add(log_row)
    counts: dict = {}
    dates: list[str] = []
    skipped = 0
    try:
        held_c, held_a = await holds(s)
        if days > 0 or job.custom == "attachments":
            log_row.cutoff = (clock.now() - timedelta(days=days)).date().isoformat()
            for tg in job.targets:
                d = days
                if code == "PJ-04" and tg.table == "dev_outbox":
                    try:
                        d = int(params.get("retention.pj_04_outbox_days") or 30)
                    except Exception:  # noqa: BLE001
                        d = 30
                skipped += await _run_target(s, tg, d, held_c, held_a, dry_run, counts, dates)
            if job.custom:
                skipped += await _custom(s, job, days, held_c, dry_run, counts, dates)
        else:
            counts["note"] = "Retention is 0, so this data is never purged."
    except Exception as e:  # noqa: BLE001
        log.exception("purge %s failed", code)
        log_row.status, log_row.error = "Failed", str(e)[:300]
    log_row.more_remaining = bool(counts.pop("_more", False))
    log_row.counts_json = counts
    log_row.skipped_hold = skipped
    if dates:
        log_row.oldest, log_row.newest = min(dates), max(dates)
    await s.flush()
    return log_row


async def run_all(s: AsyncSession, dry_run: bool = True, trigger: str = "schedule") -> dict:
    out = {}
    for code in JOBS:
        r = await run(s, code, dry_run=dry_run, trigger=trigger)
        out[code] = sum(v for v in r.counts_json.values() if isinstance(v, int))
    return out


_ = (datetime, utcnow)
