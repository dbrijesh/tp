"""One calendar for every rail (SPEC_BANK_ADMIN 5.3). Calendar and cut-off changes are config-core versions (maker, checker, effective time). Before release, the simulator lists
what the change would move. On release the change is applied to the calendar tables and the in-memory service reloads. Business days still come only from `app.core.calendars`."""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.errors import AppError
from app.core.holidays_gen import CALENDARS, holidays_for
from app.core.types import utcnow, uuid7
from app.models.bank_admin import ConfigObject, ConfigVersion
from app.models.comms import Bulletin
from app.models.entitlements import Role, UserRole
from app.models.fileops import JobDef
from app.models.identity import Company, User
from app.models.ops30 import CalendarChangeLog, CutoffExtension
from app.models.payments import Payment, RecurringSeries
from app.models.platform import Cutoff, Holiday
from app.policy import configcore

KIND = "calendar_change"
configcore.register_schema(KIND, {"change_type": str, "title": str, "calendar_codes": list, "dates": list, "name": str, "scope": str, "region": str, "rail": str, "product": str, "time": str,
                                  "effective_from": str, "source": str, "impact": dict, "notice": dict, "applied": bool, "released_at": str})
OPEN_PAYMENT = ("SCHEDULED", "PENDING_APPROVAL", "APPROVED", "PENDING_RELEASE", "AWAITING_TRANSMISSION")
FEED = {"USD-FED": "FI-157", "USD-ACH": "FI-157"}  # Federal Reserve schedules; every other calendar is a country feed (FI-158)
ACH_RAILS = ("ach_credit", "ach_debit")


def _d(x: str) -> date:
    try:
        return date.fromisoformat(x)
    except ValueError as e:
        raise AppError("VALIDATION_ERROR", f"{x} is not a date. Use YYYY-MM-DD.") from e


def validate(body: dict) -> dict:
    ct = body.get("change_type")
    if ct in ("closure", "holiday_load"):
        if not body.get("calendar_codes") or not body.get("dates"):
            raise AppError("VALIDATION_ERROR", "Choose at least one calendar and one date.")
        for c in body["calendar_codes"]:
            if c not in calendars.calendars:
                raise AppError("VALIDATION_ERROR", f"There is no calendar called {c}.")
        for x in body["dates"]:
            _d(x)
        body.setdefault("name", "Bank closure")
    elif ct == "cutoff":
        if not body.get("rail") or not body.get("time"):
            raise AppError("VALIDATION_ERROR", "Give the rail and the new cut-off time.")
        try:
            hh, mm = (int(x) for x in body["time"].split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
        except Exception as e:
            raise AppError("VALIDATION_ERROR", "Use a time like 17:00.") from e
        body.setdefault("product", "*")
        if calendars.cutoff_for(body["rail"], body["product"]) is None:
            raise AppError("VALIDATION_ERROR", f"There is no cut-off for {body['rail']} to change.")
    else:
        raise AppError("VALIDATION_ERROR", "A change is a closure, a holiday load or a cut-off.")
    return body


def _after_view(body: dict):
    """A copy of the calendar service with the change applied, so before and after can be compared without touching live data."""
    after = copy.copy(calendars)
    after.holidays = {k: set(v) for k, v in calendars.holidays.items()}
    after.cutoffs = [copy.copy(c) for c in calendars.cutoffs]
    if body["change_type"] in ("closure", "holiday_load"):
        for code in body["calendar_codes"]:
            after.holidays.setdefault(code, set()).update(body["dates"])
    else:
        c = after.cutoff_for(body["rail"], body.get("product", "*"))
        if c:
            c.time = body["time"]
    return after


async def _contacts(s: AsyncSession, company_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    q = select(User.company_id, User.display_name, User.email).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id).where(
        User.company_id.in_(company_ids or ["-"]), Role.name == "Company Administrator", User.status == "active")
    for cid, name, email in (await s.execute(q)).all():
        out.setdefault(cid, []).append({"name": name, "email": email})
    return out


async def simulate(s: AsyncSession, body: dict) -> dict:
    """SAM-243. Lists what moves, with the before and after of each item. Reads only."""
    body = validate(dict(body))
    after = _after_view(body)
    ct = body["change_type"]
    codes = set(body.get("calendar_codes") or [])
    dates = sorted(body.get("dates") or [])
    items: dict[str, list[dict]] = {"payments": [], "recurring": [], "jobs": [], "positive_pay": [], "cash": [], "cutoffs": []}
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    affected: dict[str, dict] = {}

    def touch(cid: str, what: str) -> None:
        a = affected.setdefault(cid, {"company_id": cid, "company": names.get(cid, ""), "payments": 0, "recurring": 0})
        a[what] += 1

    if ct in ("closure", "holiday_load"):
        for p in (await s.scalars(select(Payment).where(Payment.status.in_(OPEN_PAYMENT), Payment.value_date.in_(dates)))).all():
            cal = calendars.calendar_for(p.rail, p.currency)
            if cal in codes:
                new = after.roll_forward(cal, date.fromisoformat(p.value_date)).isoformat()
                items["payments"].append({"id": p.id, "reference": p.reference, "company": names.get(p.company_id, ""), "rail": p.rail, "amount": str(p.amount), "currency": p.currency, "status": p.status, "before": p.value_date, "after": new})
                touch(p.company_id, "payments")
        for r in (await s.scalars(select(RecurringSeries).where(RecurringSeries.status == "active", RecurringSeries.next_run_date.in_(dates)))).all():
            tp = r.template_payload_json or {}
            cal = calendars.calendar_for(tp.get("rail", "ach_credit"), tp.get("currency", "USD"))
            if cal in codes:
                items["recurring"].append({"id": r.id, "name": r.name or "Recurring schedule", "company": names.get(r.company_id, ""), "kind": r.kind, "before": r.next_run_date,
                                           "after": after.roll_forward(cal, date.fromisoformat(r.next_run_date)).isoformat(), "rule": "Rolls to the next business day"})
                touch(r.company_id, "recurring")
        if "USD-FED" in codes:
            cut = calendars.cutoff_for("positive_pay_decision")
            for j in (await s.scalars(select(JobDef).where(JobDef.paused.is_(False)))).all():
                sch = j.schedule_json or {}
                if not sch.get("business_days_only"):
                    continue
                for d in dates:
                    if calendars.is_business_day("USD-FED", date.fromisoformat(d)):
                        items["jobs"].append({"code": j.code, "name": j.name, "before": d, "after": f"{after.next_business_day('USD-FED', date.fromisoformat(d)).isoformat()} (next business day)"})
            for d in dates:
                if calendars.is_business_day("USD-FED", date.fromisoformat(d)):
                    items["positive_pay"].append({"window": "Positive pay decision", "before": f"{d} {cut.time if cut else ''}".strip(), "after": f"{after.next_business_day('USD-FED', date.fromisoformat(d)).isoformat()} {cut.time if cut else ''}".strip()})
        for cid, a in list(affected.items()):
            items["cash"].append({"company": a["company"], "before": "Current projection", "after": "Rerun after release"})
    else:
        rail, prod = body["rail"], body.get("product", "*")
        before = calendars.cutoff_for(rail, prod)
        items["cutoffs"].append({"rail": rail, "product": prod, "label": before.label if before else None, "before": before.time if before else None, "after": body["time"]})
        earlier = before is not None and body["time"] < before.time
        if earlier:
            rails = ACH_RAILS if rail in ("ach", "ach_same_day") else (rail,)
            for p in (await s.scalars(select(Payment).where(Payment.status.in_(OPEN_PAYMENT), Payment.rail.in_(rails), Payment.value_date >= clock.today().isoformat()))).all():
                items["payments"].append({"id": p.id, "reference": p.reference, "company": names.get(p.company_id, ""), "rail": p.rail, "amount": str(p.amount), "currency": p.currency, "status": p.status, "before": f"{p.value_date} by {before.time}", "after": f"{p.value_date} by {body['time']}"})
                touch(p.company_id, "payments")
        if rail == "positive_pay_decision":
            items["positive_pay"].append({"window": "Positive pay decision", "before": before.time if before else None, "after": body["time"]})
    contacts = await _contacts(s, list(affected))
    clients = [{**a, "contacts": contacts.get(a["company_id"], [])} for a in sorted(affected.values(), key=lambda a: a["company"])]
    counts = {k: len(v) for k, v in items.items()}
    return {"change": body, "counts": counts, "items": items, "clients": clients, "client_count": len(clients), "total": sum(counts.values()), "at": utcnow().isoformat()}


def draft_notice(body: dict, impact: dict) -> dict:
    """SAM-243: the client notice AGT-32 offers. Plain words; every number comes from the impact report."""
    if body["change_type"] == "cutoff":
        c = (impact["items"]["cutoffs"] or [{}])[0]
        title = f"Cut-off change for {c.get('label') or body['rail']}"
        text = f"The cut-off for {c.get('label') or body['rail']} moves from {c.get('before')} to {c.get('after')}. Send or approve items before the new time to keep your current value date."
    else:
        dts = ", ".join(sorted(body["dates"]))
        title = f"{body.get('name', 'Bank closure')}: {dts}"
        text = f"We will be closed on {dts} ({body.get('name', 'closure')}). Payments dated on a closed day move to the next business day."
        n = impact["counts"]["payments"] + impact["counts"]["recurring"]
        if n:
            text += f" {n} of your scheduled items move. Open Payments to see the new dates."
    return {"title": title, "text": text, "audience_count": impact["client_count"], "status": "drafted"}


# ---- lifecycle ---------------------------------------------------------------------------------------
async def _log(s: AsyncSession, key: str, v: ConfigVersion) -> None:
    """Keep the examiner log in step with the version: one row per version, updated at each step."""
    b = v.body_json or {}
    imp = (b.get("impact") or {}).get("counts") or {}
    row = await s.scalar(select(CalendarChangeLog).where(CalendarChangeLog.key == key, CalendarChangeLog.version == v.n))
    if row is None:
        row = CalendarChangeLog(id=uuid7(), key=key, version=v.n, change_type=b.get("change_type", ""), title=(b.get("title") or "")[:200], maker_id=v.maker_id)
        s.add(row)
    row.state, row.effective_at = v.state, v.effective_at
    row.approved_by = ",".join(str(c.get("user_id")) for c in (v.checkers_json or []))[:200] or None
    row.payments_moved, row.recurring_moved, row.jobs_moved = imp.get("payments", 0), imp.get("recurring", 0), imp.get("jobs", 0)
    row.clients_affected = (b.get("impact") or {}).get("client_count", 0)
    row.notice_status = (b.get("notice") or {}).get("status")


async def submit(s: AsyncSession, ctx, key: str, n: int) -> ConfigVersion:
    v = await configcore.submit(s, ctx, KIND, key, n)
    await _log(s, key, v)
    return v


async def approve(s: AsyncSession, ctx, key: str, n: int, reason: str | None) -> ConfigVersion:
    v = await configcore.approve(s, ctx, KIND, key, n, reason)
    await _log(s, key, v)
    return v


async def propose(s: AsyncSession, ctx, body: dict, comment: str | None = None) -> dict:
    body = validate(dict(body))
    impact = await simulate(s, body)
    body["impact"] = impact
    body["notice"] = draft_notice(body, impact)
    body["title"] = body.get("title") or body["notice"]["title"]
    key = f"cal-{uuid7()[:8]}"
    v = await configcore.propose(s, ctx, KIND, key, body, comment, name=body["title"])
    await _log(s, key, v)
    return {"key": key, "version": v.n, "state": v.state, "impact": impact["counts"], "clients": impact["client_count"], "notice": body["notice"]}


async def _apply(s: AsyncSession, body: dict) -> None:
    if body["change_type"] in ("closure", "holiday_load"):
        for code in body["calendar_codes"]:
            have = {h.date for h in (await s.scalars(select(Holiday).where(Holiday.calendar_code == code))).all()}
            for d in body["dates"]:
                if d not in have:
                    s.add(Holiday(calendar_code=code, date=d, name=(body.get("name") or "Closure")[:80]))
    else:
        c = await s.scalar(select(Cutoff).where(Cutoff.rail == body["rail"], Cutoff.product == body.get("product", "*")))
        if c:
            c.time = body["time"]
    await s.flush()
    await calendars.load(s)


async def release(s: AsyncSession, ctx, key: str, n: int, send_notice: bool = False, effective_at: datetime | None = None) -> dict:
    """SAM-244: an approved change goes live (now, or at its effective time) and, if the checker agreed, the notice goes to affected clients."""
    v = await configcore.activate(s, ctx, KIND, key, n, effective_at)
    sent = 0
    if send_notice:  # the checker's choice is kept on the version so a scheduled release still sends
        v.body_json = {**v.body_json, "notice": {**v.body_json["notice"], "status": "approved"}}
    if v.state == "active":
        sent = await _go_live(s, ctx, key, v)
    await _log(s, key, v)
    return {"state": v.state, "notices_sent": sent}


async def _go_live(s: AsyncSession, ctx, key: str, v: ConfigVersion) -> int:
    body = dict(v.body_json)
    await _apply(s, body)
    sent = 0
    notice = dict(body.get("notice") or {})
    if notice.get("status") == "approved":
        ids = [c["company_id"] for c in (body.get("impact") or {}).get("clients", [])]
        if ids:
            s.add(Bulletin(id=uuid7(), title=notice["title"][:160], body_md=notice["text"], priority="important", audience_json={"segments": [], "company_ids": ids}, banner=False, created_by=getattr(ctx, "user_id", None)))
            sent = len(ids)
        notice["status"] = "sent"
        notice["sent_to"] = sent
    body["notice"] = notice
    body["applied"] = True
    body["released_at"] = utcnow().isoformat()
    v.body_json = body
    if ctx is not None:
        await audit(s, ctx, "config.calendar_released", "config_object", key, after={"title": body.get("title"), "notices_sent": sent}, reason="Calendar change released")
    return sent


async def apply_due(s: AsyncSession, ctx=None) -> int:
    """Called by BJ-40: flip scheduled versions whose time has come, then apply every active calendar change that is not yet applied."""
    await configcore.activate_due(s)
    n = 0
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == KIND))).all():
        v = await s.scalar(select(ConfigVersion).where(ConfigVersion.object_id == o.id, ConfigVersion.state == "active"))
        if v and not v.body_json.get("applied"):
            await _go_live(s, ctx, o.key, v)
            await _log(s, o.key, v)
            n += 1
    return n


async def changes(s: AsyncSession) -> list[dict]:
    out = []
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == KIND).order_by(ConfigObject.created_at.desc()))).all():
        for v in (await s.scalars(select(ConfigVersion).where(ConfigVersion.object_id == o.id).order_by(ConfigVersion.n.desc()))).all():
            b = v.body_json
            out.append({"key": o.key, "version": v.n, "state": v.state, "title": b.get("title"), "change_type": b.get("change_type"), "dates": b.get("dates"), "calendar_codes": b.get("calendar_codes"), "rail": b.get("rail"),
                        "time": b.get("time"), "maker_id": v.maker_id, "approvals": v.checkers_json, "effective_at": v.effective_at.isoformat() if v.effective_at else None,
                        "impact": (b.get("impact") or {}).get("counts"), "clients": (b.get("impact") or {}).get("client_count"), "notice": b.get("notice"), "applied": b.get("applied", False), "created_at": v.created_at.isoformat()})
    return out


# ---- holiday loads (FI-157, FI-158) -------------------------------------------------------------------
async def load_holidays(s: AsyncSession, ctx, code: str, year: int) -> dict:
    """SAM-241. The simulated feed delivers a year of holidays; anything not already in the calendar becomes a draft change that needs approval."""
    if code not in CALENDARS or code not in calendars.calendars:
        raise AppError("VALIDATION_ERROR", f"There is no holiday feed for {code}.")
    have = calendars.holidays.get(code, set())
    new = {d: n for d, n in holidays_for(code, range(year, year + 1)) if d not in have}
    feed = FEED.get(code, "FI-158")
    if not new:
        return {"interface": feed, "calendar": code, "year": year, "new": 0, "key": None}
    res = await propose(s, ctx, {"change_type": "holiday_load", "calendar_codes": [code], "dates": sorted(new), "name": f"{code} holidays {year}", "source": feed}, f"Holiday load {year} from {feed}")
    return {"interface": feed, "calendar": code, "year": year, "new": len(new), "dates": sorted(new), **res}


# ---- cut-off console (SAM-245) -----------------------------------------------------------------------
def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


async def extensions_active(s: AsyncSession, day: str | None = None) -> list[CutoffExtension]:
    return list((await s.scalars(select(CutoffExtension).where(CutoffExtension.status == "active", CutoffExtension.day == (day or clock.today().isoformat())))).all())


async def console(s: AsyncSession) -> dict:
    """Live countdown per rail and window, items pending by client and value, predicted arrivals from the same weekday's history."""
    now = clock.now()
    today = now.date()
    rails = []
    names = {c.id: c.name for c in (await s.scalars(select(Company))).all()}
    exts = await extensions_active(s)
    for c in sorted(calendars.cutoffs, key=lambda c: (c.rail, c.product)):
        st = calendars.cutoff_status(c.rail if c.rail != "ach" else "ach_credit", now, c.product)
        pr = ACH_RAILS if c.rail in ("ach", "ach_same_day") else (c.rail,)
        pend = (await s.scalars(select(Payment).where(Payment.status.in_(OPEN_PAYMENT), Payment.value_date == today.isoformat(), Payment.rail.in_(pr)))).all()
        by: dict[str, dict] = {}
        for p in pend:
            r = by.setdefault(p.company_id, {"company_id": p.company_id, "company": names.get(p.company_id, ""), "items": 0, "value": 0})
            r["items"] += 1
            r["value"] += p.amount
        seen = 0
        for w in range(1, 9):
            seen += len((await s.scalars(select(Payment.id).where(Payment.rail.in_(pr), Payment.value_date == (today - timedelta(weeks=w)).isoformat()))).all())
        rails.append({"rail": c.rail, "product": c.product, "label": c.label, "cutoff": c.time, "tz": c.tz, "state": st["state"], "minutes_left": st["minutes_left"], "open": st["open"], "business_day": st["business_day"],
                      "pending_items": len(pend), "pending_value": str(sum((p.amount for p in pend), 0)), "pending_by_client": sorted(({**r, "value": str(r["value"])} for r in by.values()), key=lambda r: -r["items"])[:8],
                      "predicted_more": max(round(seen / 8) - len(pend), 0), "extensions": [{"id": e.id, "until": e.until, "company": names.get(e.company_id) if e.company_id else "All clients"} for e in exts if e.rail == c.rail]})
    return {"as_of": now.isoformat(), "rails": rails}


async def extend(s: AsyncSession, ctx, rail: str, minutes: int, reason: str, company_id: str | None) -> dict:
    """One-click extension. The approval limit comes from the admin_change policy `cutoff_extension`, never from code."""
    from app.policy import store

    c = calendars.cutoff_for(rail)
    if c is None:
        raise AppError("VALIDATION_ERROR", f"{rail} has no cut-off to extend.")
    if not reason.strip():
        raise AppError("VALIDATION_ERROR", "Give a reason for holding the cut-off open.")
    if minutes <= 0:
        raise AppError("VALIDATION_ERROR", "Extend by at least one minute.")
    until_m = _minutes(c.time) + minutes
    if until_m >= 24 * 60:
        raise AppError("VALIDATION_ERROR", "A cut-off cannot run past midnight. Choose fewer minutes.")
    until = f"{until_m // 60:02d}:{until_m % 60:02d}"
    dec = await store.decide(s, "admin_change.cutoff_extension", {"minutes": minutes, "all_clients": company_id is None}, "staff", getattr(ctx, "user_id", None))
    needs = dec.decision == "require_approval"
    e = CutoffExtension(id=uuid7(), rail=rail, company_id=company_id, day=clock.today().isoformat(), until=until, minutes=minutes, reason=reason.strip(), status="pending" if needs else "active", requested_by=ctx.user_id,
                        decision_json={"decision": dec.decision, "reasons": dec.reasons})
    s.add(e)
    await audit(s, ctx, "config.cutoff_extension_requested", "cutoff_extension", e.id, after={"rail": rail, "minutes": minutes, "until": until, "all_clients": company_id is None, "status": e.status}, reason=reason)
    await s.flush()
    if not needs:
        await calendars.load(s)
    return {"id": e.id, "status": e.status, "until": until, "needs_approval": needs, "reasons": dec.reasons}


async def decide_extension(s: AsyncSession, ctx, eid: str, approve: bool, reason: str | None) -> dict:
    e = await s.get(CutoffExtension, eid)
    if e is None or e.status != "pending":
        raise AppError("NOT_FOUND", "There is no pending extension with that id.")
    if e.requested_by == ctx.user_id:
        raise AppError("FORBIDDEN", "You asked for this extension, so someone else has to approve it.")
    e.status = "active" if approve else "rejected"
    e.decided_by = ctx.user_id
    await audit(s, ctx, "config.cutoff_extension_decided", "cutoff_extension", e.id, after={"approved": approve}, reason=reason or ("Approved" if approve else "Rejected"))
    await s.flush()
    await calendars.load(s)
    return {"id": e.id, "status": e.status}
