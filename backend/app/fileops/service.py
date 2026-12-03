"""FileOps orchestration: scheduling (business-calendar aware), polling inbound channels, outbound generation, batch jobs, SLA monitor, dependency DAG (SPEC_ENHANCEMENTS 5.5)."""
from __future__ import annotations

import fnmatch
import hashlib
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.calendars import calendars
from app.core.clock import clock
from app.core.types import utcnow, uuid7
from app.fileops import channels, pipeline, registry
from app.formats import nacha
from app.models.accounts import Account
from app.models.fileops import FileInstance, Interface, JobDef, JobRun, Partner, SlaEvent
from app.models.identity import LegalEntity
from app.models.ops import PPException
from app.models.payments import Payment

log = logging.getLogger("etreasury.fileops")
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
CAL = "USD-FED"


# ---- schedule evaluation (FOPS-15) ---------------------------------------------------------------------------------
def _hm(t: str) -> tuple[int, int]:
    h, m = t.split(":")
    return int(h), int(m)


def is_business_day(d: date) -> bool:
    return calendars.is_business_day(CAL, d)


def nth_business_day(d: date) -> int:
    n, cur = 0, d.replace(day=1)
    while cur <= d:
        n += 1 if is_business_day(cur) else 0
        cur += timedelta(days=1)
    return n


def slot_due(sched: dict, now: datetime, last_run: datetime | None) -> bool:
    """True when a scheduled slot has passed since the last run. `now` is bank time. Event/manual schedules are never time-due."""
    kind = sched.get("kind", "event")
    if kind == "event":
        return False
    today = now.date()
    if sched.get("business_days_only") and not is_business_day(today):
        return False
    last = last_run.astimezone(now.tzinfo) if last_run else None

    def passed(t: str) -> bool:
        h, m = _hm(t)
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return slot <= now and (last is None or last < slot)

    if kind in ("daily", "windows"):
        return any(passed(t) for t in sched.get("times", []))
    if kind == "weekly":
        return WEEKDAYS[today.weekday()] == sched.get("weekday", "mon") and any(passed(t) for t in sched.get("times", ["03:00"]))
    if kind == "monthly":
        return nth_business_day(today) == sched.get("nth_business_day", 1) and is_business_day(today) and any(passed(t) for t in sched.get("times", ["03:00"]))
    if kind == "intraday":
        a, b = sched.get("window", ["00:00", "23:59"])
        (ah, am), (bh, bm) = _hm(a), _hm(b)
        lo, hi = now.replace(hour=ah, minute=am, second=0, microsecond=0), now.replace(hour=bh, minute=bm, second=59, microsecond=0)
        if not (lo <= now <= hi):
            return False
        return last is None or last < lo or (now - last) >= timedelta(minutes=sched.get("interval_min", 30))
    return False


# ---- inbound ------------------------------------------------------------------------------------------------------
def _pattern(iface: dict) -> str:
    return iface.get("file_pattern", f"{iface['id']}_*").replace("{yyyymmdd}", "*")


async def poll_interface(s: AsyncSession, code: str, trigger: str = "schedule", user_id: str | None = None, as_of: str | None = None) -> list[JobRun]:
    """Pick up every waiting file for the interface and run it. Paused interfaces and partners leave files queued (FOPS-19)."""
    iface = registry.interfaces()[code]
    row = await s.scalar(select(Interface).where(Interface.code == code))
    partner = await s.scalar(select(Partner).where(Partner.code == iface["partner"]))
    if (row and (row.paused or row.status != "active")) or (partner and partner.paused):
        return []
    ch = channels.channel(iface.get("channel", "local"))
    pend = ch.list_inbound(iface["partner"], _pattern(iface))
    runs = []
    for p in pend:
        data = ch.read(p)
        run = await pipeline.process_file(s, code, p.name, data, trigger=trigger, requested_by=user_id, channel=ch.code, as_of=as_of, source_path=str(p.path))
        dest = ch.archive(p, run.id, ok=run.status.startswith("Completed"))
        if run.file_instance_id:
            fi = await s.get(FileInstance, run.file_instance_id)
            if fi:
                fi.archive_path = str(dest)
                fi.path = str(dest)
        runs.append(run)
    await s.flush()
    return runs


async def run_now(s: AsyncSession, code: str, user_id: str | None = None, params: dict | None = None) -> list[JobRun]:
    """'Run now' button (FOPS-22): inbound interfaces poll their channel; outbound interfaces generate and deliver."""
    iface = registry.interfaces()[code]
    if iface["direction"] == "out":
        return [await run_outbound(s, code, user_id=user_id, params=params)]
    return await poll_interface(s, code, trigger="manual", user_id=user_id)


# ---- outbound (FOPS pipeline: extract -> map -> format -> totals -> deliver -> await ack) --------------------------------------------
async def run_outbound(s: AsyncSession, code: str, user_id: str | None = None, params: dict | None = None, trigger: str = "manual", test: bool = False) -> JobRun:
    iface = registry.interfaces()[code]
    idb = await s.scalar(select(Interface).where(Interface.code == code))
    run = JobRun(id=uuid7(), job_code=code, interface_id=idb.id if idb else None, trigger=trigger, as_of_date=clock.today().isoformat(), requested_by=user_id, status="Processing", params_json=params or {}, sandbox=test)
    s.add(run)
    try:
        handler = iface.get("handler", "generic")
        if handler == "nacha_out":
            name, data, n, total = await _extract_nacha(s, params or {})
        elif handler == "ach_rules_out":
            name, data, n, total = await _extract_ach_rules(s, iface, dry=test)
        elif handler == "arps_decisions_out":
            name, data, n, total = await _extract_decisions(s)
        elif handler in ("ach_review_decisions_out", "ach_auth_decisions_out"):
            from app.fileops import pospay25
            name, data, n, total = await pospay25.extract_ach_decisions(s, iface, review=handler == "ach_review_decisions_out")
        elif handler in ("billing_service_out", "billing_count_out", "user_state_out", "configurable_out"):
            from app.fileops import extracts
            fn = {"billing_service_out": extracts.billing_service, "billing_count_out": extracts.billing_counts, "user_state_out": extracts.user_state, "configurable_out": extracts.configurable}[handler]
            name, data, n, total = await fn(s, iface)
        else:
            name, data, n, total = _empty_outbound(iface)
        run.totals_json = {"controls": [{"name": "record_count", "expected": str(n), "actual": str(n), "matched": True}]}
        if test:  # FOPS-34: a marked test file for the partner, kept apart from real deliveries
            name = "TEST_" + name
            d = channels.root() / "test_packs" / code.lower()
            d.mkdir(parents=True, exist_ok=True)
            dest = d / name
            dest.write_bytes(data)
            run.params_json = {**(run.params_json or {}), "test": True, "file": name}
            run.counts_json = {"read": n, "valid": n, "rejected": 0, "loaded": 0}
            run.status = "Completed"
            run.ended_at = utcnow()
            await s.flush()
            return run
        ch = channels.channel(iface.get("channel", "local"))
        dest = ch.deliver(iface["partner"], name, data, destination=iface["id"].lower())
        fi = FileInstance(id=uuid7(), interface_code=code, name=name, direction="out", sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data), channel=ch.code,
                          received_at=utcnow(), status="sent", path=str(dest), archive_path=str(dest))
        s.add(fi)
        run.file_instance_id = fi.id
        if ch.code == "tibco":
            await channels.log_tibco(s, iface["id"].lower(), data, code, dest)
        run.counts_json = {"read": n, "valid": n, "rejected": 0, "loaded": n}
        run.status = "Completed"
        await pipeline._sla_update(s, iface, run)
        await pipeline._partner_health(s, iface["partner"], True)
        if handler == "nacha_out":
            await _mark_sent(s, name, params or {})
    except Exception as e:  # noqa: BLE001
        log.exception("outbound failed")
        run.status, run.error, run.failed_stage = "Failed", str(e)[:300], "deliver"
        await pipeline._partner_health(s, iface["partner"], False)
    run.ended_at = utcnow()
    await s.flush()
    return run


def _empty_outbound(iface: dict) -> tuple[str, bytes, int, Decimal]:
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    body = f"H{clock.today():%Y%m%d}{iface['id']:<8}0001".ljust(80) + "\n" + f"T{0:08d}{0:015d}".ljust(80) + "\n"
    return f"{iface.get('host_file_name') or iface['id']}_{stamp}.out", body.encode(), 0, Decimal(0)


async def _ach_candidates(s: AsyncSession) -> list[Payment]:
    rows = (await s.scalars(select(Payment).where(Payment.rail.in_(("ach_credit", "ach_debit")), Payment.direction == "OUT", Payment.status == "AWAITING_TRANSMISSION"))).all()
    return [p for p in rows if not (p.behaviour_json or {}).get("fileops_file")]


async def _extract_nacha(s: AsyncSession, params: dict) -> tuple[str, bytes, int, Decimal]:
    from app.domain.payments import messages, rules
    pays = await _ach_candidates(s)
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    if not pays:
        return f"FI-032_{stamp}.ach", b"", 0, Decimal(0)
    groups: dict[tuple, list[Payment]] = {}
    for p in pays:
        groups.setdefault((p.company_id, p.debit_account_id, p.sec_code or "CCD", p.ach_entry_desc or "PAYMENT", p.effective_date or p.value_date, p.same_day_ach), []).append(p)
    batches, total = [], Decimal(0)
    for (co, acct_id, sec, desc, eff, same_day), plist in groups.items():
        debit = await s.get(Account, acct_id)
        le = await s.get(LegalEntity, debit.legal_entity_id) if debit else None
        entries = []
        for p in plist:
            b = p.one_time_payee_json or {}
            tc = ("22" if b.get("account_type") != "savings" else "32") if p.rail == "ach_credit" else ("27" if b.get("account_type") != "savings" else "37")
            entries.append(nacha.AchEntry(tc, b.get("routing_number") or "", rules.snap_number(b), nacha.cents(p.amount), p.reference[-15:], (b.get("name") or "")[:22], trace=p.trace_number or "", reference=p.reference))
            total += p.amount
        tax = "".join(ch for ch in ((le.tax_id if le else "") or "") if ch.isdigit()) or "1234567890"
        batches.append(nacha.AchBatch((le.name if le else "COMPANY")[:16], f"1{tax}"[:10], sec, desc, date.fromisoformat(eff), messages.DEMO_ABA[:8], entries=entries, same_day=same_day))
    text = nacha.build_file(batches, messages.DEMO_ABA, "1550000001", "DEMO BANK", "DEMO BANK TREASURY")
    params["_ids"] = [p.id for p in pays]
    return f"FI-032_{stamp}.ach", text.encode(), len(pays), total


async def _mark_sent(s: AsyncSession, name: str, params: dict) -> None:
    for pid in params.get("_ids", []):
        p = await s.get(Payment, pid)
        if p:
            p.behaviour_json = {**(p.behaviour_json or {}), "fileops_file": name}


async def _extract_ach_rules(s: AsyncSession, iface: dict, dry: bool = False) -> tuple[str, bytes, int, Decimal]:
    """FI-037: approved ACH authorization rules waiting for PEP+, in the fixed layout. Each is marked Sent until FI-038 acknowledges it."""
    from app.domain.pospay import ach_rules
    from app.fileops import codec
    lay = registry.get_layout(iface["layout"])
    recs = {r.code: r for r in lay.records}
    rules = await ach_rules.pending_for_sync(s)
    amap = {}
    for a in (await s.scalars(select(Account).where(Account.id.in_({r.account_id for r in rules})))).all() if rules else []:
        from app.core import security
        amap[a.id] = security.decrypt(a.account_number_enc) if a.account_number_enc else a.id[:12]
    rows, total = [codec.build_record({"rec": "H", "file_date": clock.today().isoformat(), "interface": iface["id"], "seq": 1}, lay, recs["H"])], Decimal(0)
    for r in rules:
        amt = r.exact_amount if r.rule_type == "single" else (r.max_amount or Decimal(0))
        total += amt
        rows.append(codec.build_record({"rec": "D", "key": r.id[:12], "account": amap[r.account_id], "value_date": (r.expires_at or "9999-12-31"), "amount": amt,
                                        "status": {"single": "SG", "threshold": "TH", "any": "AN"}[r.rule_type], "description": f"{r.originator_company_id} {','.join(r.sec_codes) or 'ALL'}"[:30]}, lay, recs["D"]))
        if not dry:  # a test run builds the file but does not mark the rules as sent
            r.sync_status = "Sent"
    rows.append(codec.build_record({"rec": "T", "count": len(rules), "total": total}, lay, recs["T"]))
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    return f"FI-037_{stamp}.dat", codec.join_records(rows, lay), len(rules), total


async def _extract_decisions(s: AsyncSession) -> tuple[str, bytes, int, Decimal]:
    today = clock.today().isoformat()
    rows = (await s.scalars(select(PPException).where(PPException.kind == "check", PPException.exception_date == today, PPException.status.in_(("paid", "returned", "defaulted"))))).all()
    lines, total = [], Decimal(0)
    from app.fileops.pospay25 import add_trail
    for e in rows:
        lines.append(f"D{e.check_number or '':<12}{('P' if e.status == 'paid' else 'R'):<2}{int(e.amount * 100):015d}".ljust(80))
        total += e.amount
        if not any(t["step"].startswith("Decision sent") for t in (e.trail_json or [])):
            add_trail(e, "Decision sent", f"{'Pay' if e.status == 'paid' else 'Return'} sent to the bank on FI-068", "ISO2")
    stamp = clock.bank_now().strftime("%Y%m%d%H%M%S")
    body = "\n".join([f"H{today.replace('-', '')}FI-068  0001".ljust(80), *lines, f"T{len(lines):08d}{int(total * 100):015d}".ljust(80)]) + "\n"
    return f"FI-068_{stamp}.dec", body.encode(), len(rows), total


# ---- batch jobs ---------------------------------------------------------------------------------------------------
async def _job_expire_grants(s: AsyncSession) -> dict:
    from app.entitlements import admin as eadm
    from app.entitlements import governance as gov
    # ENT-18 expire grants, ENT-19 escalate overdue recertification lines, ENT-29 end emergency access that ran out
    return {"expired": await eadm.expire_grants(s), "escalated": await gov.escalate_overdue(s), "break_glass_expired": await gov.expire_break_glass(s)}


async def default_decisions(s: AsyncSession, only: set[str] | None = None) -> dict:
    """BJ-11: at the decision cut-off, open check exceptions take the default decision (Return). `only` limits it to given exception ids (tests, targeted reruns)."""
    from app.domain.pospay import service as pp
    today = clock.today().isoformat()
    rows = (await s.scalars(select(PPException).where(PPException.status == "open", PPException.exception_date <= today))).all()
    n = 0
    for e in rows:
        if only is not None and e.id not in only:
            continue
        try:
            await pp.decide(s, None, e, "return", "No decision before the cut-off. The default decision was applied.", system=True)
            n += 1
        except Exception:  # noqa: BLE001
            log.exception("default decision failed")
    return {"defaulted": n}


async def _job_analyze(s: AsyncSession) -> dict:
    await s.execute(__import__("sqlalchemy").text("ANALYZE"))
    return {"analyzed": True}


async def _job_sla(s: AsyncSession) -> dict:
    return await sla_monitor(s)


async def _job_mature_prenotes(s: AsyncSession) -> dict:
    """BJ-20: prenotes past their waiting period with no return become Active; ACH rules about to expire raise an alert; scheduled config changes take effect."""
    from app.domain.payees import recipients2
    from app.domain.pospay import ach_rules
    from app.sam import config as samcfg
    return {"matured": await recipients2.mature_prenotes(s), "rule_alerts": await ach_rules.expiry_alerts(s), "config_applied": await samcfg.apply_due(s)}


async def _job_daily_brief(s: AsyncSession) -> dict:
    from app.agents.jobs import job_daily_brief
    return await job_daily_brief(s)


JOB_HANDLERS = {"BJ-22": _job_daily_brief, "BJ-20": _job_mature_prenotes, "BJ-13": _job_expire_grants, "BJ-11": default_decisions, "BJ-15": _job_analyze, "BJ-19": _job_sla}


async def run_job(s: AsyncSession, code: str, user_id: str | None = None, trigger: str = "manual") -> JobRun:
    j = registry.jobs().get(code) or registry.interfaces().get(code)
    run = JobRun(id=uuid7(), job_code=code, trigger=trigger, as_of_date=clock.today().isoformat(), requested_by=user_id, status="Processing")
    s.add(run)
    jd = await s.scalar(select(JobDef).where(JobDef.code == code))
    try:
        from app.fileops import batch25
        from app.bankadmin import jobs as bank_jobs
        from app.cash import agents as cash_agents
        fn = JOB_HANDLERS.get(code) or batch25.HANDLERS.get(code) or cash_agents.HANDLERS.get(code) or bank_jobs.HANDLERS.get(code)
        res = await fn(s) if fn else {"note": "No work to do in the simulator."}
        run.counts_json, run.status = {"read": 0, "valid": 0, "rejected": 0, "loaded": sum(v for v in res.values() if isinstance(v, int))}, "Completed"
        run.params_json = {"result": {k: v for k, v in res.items() if isinstance(v, (int, str, bool))}}
    except Exception as e:  # noqa: BLE001
        log.exception("job failed %s", code)
        run.status, run.error = "Failed", str(e)[:300]
    run.ended_at = utcnow()
    if jd:
        jd.last_run_at = utcnow()
    _ = j
    await s.flush()
    return run


# ---- SLA monitor (FOPS-17, BJ-19) ---------------------------------------------------------------------------------------------
def _at(day: date, hm: str, tz) -> datetime:  # noqa: ANN001
    h, m = _hm(hm)
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


async def sla_monitor(s: AsyncSession) -> dict:
    """For every inbound interface due today: Expected -> Late (past expected) -> Missing (past latest). Raises alerts on Late and Missing."""
    now = clock.bank_now()
    today = now.date()
    bd = today.isoformat()
    changed = {"late": 0, "missing": 0}
    rows = {r.interface_code: r for r in (await s.scalars(select(SlaEvent).where(SlaEvent.business_date == bd))).all()}
    paused_partners = {p.code for p in (await s.scalars(select(Partner).where(Partner.paused.is_(True)))).all()}
    for code, iface in registry.interfaces().items():
        sched = iface["schedule"]
        if iface["direction"] == "out" or sched["kind"] not in ("daily", "windows") or not iface.get("sla", {}).get("latest"):
            continue
        if sched.get("business_days_only") and not is_business_day(today):
            continue
        if iface["partner"] in paused_partners:
            continue
        expected = _at(today, sched["times"][0], now.tzinfo)
        latest = _at(today, iface["sla"]["latest"], now.tzinfo)
        row = rows.get(code)
        if row is None:
            row = SlaEvent(id=uuid7(), interface_code=code, business_date=bd, state="Expected", expected_at=expected.astimezone(utcnow().tzinfo), latest_at=latest.astimezone(utcnow().tzinfo))
            s.add(row)
        if row.state in ("Completed", "Completed with rejects", "Failed", "Processing", "Arrived"):
            continue
        new = "Expected"
        if now > latest:
            new = "Missing"
        elif now > expected:
            new = "Late"
        if new != row.state:
            row.state = new
            if new in ("Late", "Missing"):
                changed[new.lower()] += 1
                from app.fileops.notify import notify_staff
                await notify_staff(s, "fileops.sla", f"{code} {iface['name']} is {new.lower()}", f"Expected by {sched['times'][0]}, latest {iface['sla']['latest']}.",
                                   f"/sam/fileops/interfaces/{code}", "critical" if new == "Missing" else "warning", dedupe_key=f"sla:{code}:{new}")
    await s.flush()
    return changed


# ---- tick: called by the scheduler every minute --------------------------------------------------------------------------------
async def tick(s: AsyncSession) -> dict:
    now = clock.bank_now()
    ran = {"polled": 0, "jobs": 0, "files": 0}
    paused = {r.code for r in (await s.scalars(select(JobDef).where(JobDef.paused.is_(True)))).all()}
    defs = {d.code: d for d in (await s.scalars(select(JobDef))).all()}
    done_today = {r.job_code for r in (await s.scalars(select(JobRun).where(JobRun.as_of_date == now.date().isoformat(), JobRun.status.in_(("Completed", "Completed with rejects"))))).all()}
    for code, iface in registry.interfaces().items():
        if code in paused:
            continue
        if iface["direction"] == "in":
            runs = await poll_interface(s, code)
            ran["files"] += len(runs)
            ran["polled"] += 1
    for code, j in registry.jobs().items():
        d = defs.get(code)
        if code in paused or d is None:
            continue
        deps_ok = all(dep in done_today or dep not in registry.interfaces() and dep not in registry.jobs() for dep in j.get("depends_on", [])) if j.get("depends_on") else True
        if deps_ok and slot_due(j["schedule"], now, d.last_run_at):
            await run_job(s, code, trigger="schedule")
            ran["jobs"] += 1
    from app.fileops import workflows

    ran.update(await workflows.tick(s))
    await sla_monitor(s)
    return ran


# ---- DAG status for today (FOPS-16, FOPS-23) -----------------------------------------------------------------------------------------
async def dag_today(s: AsyncSession) -> dict:
    bd = clock.today().isoformat()
    status: dict[str, str] = {}
    for r in (await s.scalars(select(SlaEvent).where(SlaEvent.business_date == bd))).all():
        status[r.interface_code] = r.state
    for r in (await s.execute(select(JobRun.job_code, JobRun.status).where(JobRun.as_of_date == bd).order_by(JobRun.started_at))).all():
        status[r[0]] = r[1]
    nodes = [{"id": k, "name": v["name"], "kind": "interface", "status": status.get(k, "Expected")} for k, v in registry.interfaces().items()] + \
            [{"id": k, "name": v["name"], "kind": "job", "status": status.get(k, "Expected")} for k, v in registry.jobs().items()]
    return {"business_date": bd, "nodes": nodes, "edges": [{"from": a, "to": b} for a, b in registry.dag_edges()]}


async def counts_by_status(s: AsyncSession) -> dict:
    rows = (await s.execute(select(JobRun.status, func.count()).group_by(JobRun.status))).all()
    return dict(rows)


_ = fnmatch
