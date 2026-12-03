"""Event-driven alerts (SPEC_BANK_ADMIN 6.4). The engine reads new events from the event store, finds the definitions that match, works out who should hear about each one, and delivers
through the user's channels with quiet hours, digests, merging, retry and fallback. Definitions are YAML seed plus config-core versions (maker, checker, effective date)."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.alerts2 import AlertAttempt, AlertCursor, AlertEvent, AlertPreference
from app.models.bank_admin import BizEvent, ConfigObject
from app.models.comms import Alert, ContactPoint, NotificationDelivery
from app.models.entitlements import Role, RolePermission, UserRole
from app.models.identity import User
from app.policy import configcore, core
from app.simulators import notifications

KIND = "alert_definition"
CHANNELS = ("in_app", "email", "sms", "push", "webhook")
BACKOFF_MIN = (1, 5, 30)  # retry delays for a failure that may pass
MAX_ATTEMPTS = len(BACKOFF_MIN) + 1
configcore.register_schema(KIND, {"key": str, "name": str, "category": str, "severity": str, "mandatory": bool, "urgent": bool, "subscribable": bool, "triggers": list, "filter": dict,
                                  "params": dict, "audience": list, "default_channels": list, "dedupe_minutes": int, "templates": dict})
SIM_FAILS: dict[str, int] = {}  # channel -> how many sends fail before one passes; set by tests and the dev panel to show retry and fallback


class TransientError(Exception):
    """A send failed in a way that may pass on a retry."""


@lru_cache(maxsize=1)
def seed_catalog() -> dict[str, dict]:
    d = yaml.safe_load((Path(__file__).resolve().parent / "catalog.yaml").read_text(encoding="utf-8"))
    return {a["key"]: a for a in d["alerts"]}


def validate_definition(d: dict) -> dict:
    if not d.get("key") or not re.fullmatch(r"[a-z][a-z0-9_]{2,58}", d["key"]):
        raise AppError("VALIDATION_ERROR", "Give the alert a key in lower case, such as wire_in_over.")
    if not d.get("name"):
        raise AppError("VALIDATION_ERROR", "Give the alert a name.")
    if d.get("severity", "info") not in ("info", "warning", "critical"):
        raise AppError("VALIDATION_ERROR", "Severity is info, warning or critical.")
    if not d.get("triggers"):
        raise AppError("VALIDATION_ERROR", "Name at least one event type that triggers the alert.")
    if d.get("mandatory") and d.get("subscribable"):
        raise AppError("VALIDATION_ERROR", "An alert cannot be both mandatory and optional.")
    aud = d.get("audience") or []
    if not aud:
        raise AppError("VALIDATION_ERROR", "Say who receives the alert.")
    for a in aud:
        if a.get("type") not in ("actor", "company_admins", "approvers", "permission") or (a["type"] == "permission" and not a.get("permission")):
            raise AppError("VALIDATION_ERROR", "Audience is the user who acted, company admins, approvers, or holders of a permission.")
    ch = d.get("default_channels") or ["in_app"]
    if any(c not in CHANNELS for c in ch):
        raise AppError("VALIDATION_ERROR", f"Channels are {', '.join(CHANNELS)}.")
    if d.get("filter"):
        errs = core._check_cond(d["filter"])
        if errs:
            raise AppError("VALIDATION_ERROR", "The filter is not valid: " + errs[0])
    d.setdefault("category", "general")
    d.setdefault("default_channels", ["in_app"])
    d.setdefault("dedupe_minutes", 30)
    d.setdefault("templates", {})
    return d


async def definitions(s: AsyncSession) -> dict[str, dict]:
    """The seed with active config-core versions laid over it. A version can change a seed alert or add a new one."""
    out = {k: dict(v) for k, v in seed_catalog().items()}
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == KIND))).all():
        body = await configcore.get(s, KIND, o.key)
        if body:
            out[o.key] = {**body, "key": o.key}
    return out


# ---- matching and audience ---------------------------------------------------------------------------
def _num(v):
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        return v
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return v


def facts_of(ev: BizEvent) -> dict:
    f = {"type": ev.type, "actor_type": ev.actor_type, "actor_id": ev.actor_id, "company_id": ev.company_id, "subject_type": ev.subject_type, "subject_id": ev.subject_id, "channel": ev.channel, "risk_score": ev.risk_score}
    pay = ev.payload_json or {}
    for k, v in {**(pay.get("after") if isinstance(pay.get("after"), dict) else {}), **pay}.items():
        if not isinstance(v, (dict, list)):
            f.setdefault(k, _num(v) if k in ("amount", "threshold", "hours", "minutes") else v)
    return f


def _filled(cond, params: dict):
    if isinstance(cond, dict):
        return {k: _filled(v, params) for k, v in cond.items()}
    if isinstance(cond, list):
        return [_filled(x, params) for x in cond]
    if isinstance(cond, str) and re.fullmatch(r"\{(\w+)\}", cond):
        return params.get(cond[1:-1], cond)
    return cond


def trigger_match(d: dict, etype: str) -> bool:
    return any(etype == t or (t.endswith(".*") and etype.startswith(t[:-1])) for t in d.get("triggers", []))


def filter_match(d: dict, facts: dict, params: dict | None = None) -> bool:
    if not d.get("filter"):
        return True
    return core.matches(_filled(d["filter"], {**(d.get("params") or {}), **(params or {})}), facts)


async def _holders(s: AsyncSession, company_id: str | None, perm: str) -> list[str]:
    q = select(User.id).join(UserRole, UserRole.user_id == User.id).join(RolePermission, RolePermission.role_id == UserRole.role_id).where(RolePermission.permission_code == perm, User.status == "active")
    if company_id:
        q = q.where(User.company_id == company_id)
    return list(dict.fromkeys((await s.scalars(q)).all()))


async def audience(s: AsyncSession, d: dict, ev: BizEvent) -> list[str]:
    ids: list[str] = []
    for a in d["audience"]:
        t = a["type"]
        if t == "actor" and ev.actor_id and ev.actor_type == "client_user":
            ids.append(ev.actor_id)
        elif t == "company_admins" and ev.company_id:
            ids += list((await s.scalars(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id).where(User.company_id == ev.company_id, Role.name == "Company Administrator", User.status == "active"))).all())
        elif t == "approvers" and ev.company_id:
            ids += await _holders(s, ev.company_id, "transfers.single.approve")
        elif t == "permission" and ev.company_id:
            ids += await _holders(s, ev.company_id, a["permission"])
    users = (await s.scalars(select(User).where(User.id.in_(list(dict.fromkeys(ids)) or ["-"]), User.status == "active"))).all()
    return [u.id for u in users if u.user_type == "client"]


def render(d: dict, channel: str, facts: dict) -> tuple[str, str | None]:
    tpl = (d.get("templates") or {}).get(channel) or (d.get("templates") or {}).get("in_app") or {"title": d["name"], "body": None}

    class Blank(dict):
        def __missing__(self, k):  # a field the event does not carry is left out, never an error
            return ""

    fill = Blank({**{k: v for k, v in (d.get("params") or {}).items()}, **{k: ("" if v is None else v) for k, v in facts.items()}})
    return tpl["title"].format_map(fill), (tpl.get("body") or "").format_map(fill) or None


# ---- preferences and timing --------------------------------------------------------------------------
async def prefs_for(s: AsyncSession, user_id: str, key: str) -> tuple[AlertPreference | None, AlertPreference | None]:
    rows = {p.alert_key: p for p in (await s.scalars(select(AlertPreference).where(AlertPreference.user_id == user_id, AlertPreference.alert_key.in_([key, "*"])))).all()}
    return rows.get(key), rows.get("*")


def _local(now: datetime, tz: str | None) -> datetime:
    try:
        return now.astimezone(ZoneInfo(tz or "America/New_York"))
    except Exception:  # noqa: BLE001
        return now.astimezone(ZoneInfo("America/New_York"))


def quiet_until(now: datetime, start: str | None, end: str | None, tz: str | None) -> datetime | None:
    """If `now` falls inside the user's quiet hours (in their own time zone), return when the quiet period ends."""
    if not start or not end:
        return None
    loc = _local(now, tz)
    cur = loc.strftime("%H:%M")
    inside = (start <= cur < end) if start <= end else (cur >= start or cur < end)
    if not inside:
        return None
    hh, mm = (int(x) for x in end.split(":"))
    stop = loc.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if stop <= loc:
        stop += timedelta(days=1)
    return stop.astimezone(now.tzinfo)


def digest_boundary(now: datetime, kind: str, tz: str | None) -> datetime:
    loc = _local(now, tz)
    nxt = (loc.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)) if kind == "hourly" else (loc.replace(hour=8, minute=0, second=0, microsecond=0) + (timedelta(days=1) if loc.hour >= 8 else timedelta()))
    return nxt.astimezone(now.tzinfo)


# ---- delivery ----------------------------------------------------------------------------------------
async def _contact(s: AsyncSession, u: User, kind: str) -> str | None:
    cps = (await s.scalars(select(ContactPoint).where(ContactPoint.user_id == u.id, ContactPoint.type == kind))).all()
    ok = [c for c in cps if c.verified_at and c.opted_in]
    if ok:
        return ok[0].value
    if cps:
        return None
    return u.email if kind == "email" else u.mobile if kind in ("sms", "voice") else f"push:{u.login_id}" if kind == "push" else None


async def _send_one(s: AsyncSession, ev: AlertEvent, ch: str, u: User, title: str, body: str | None) -> tuple[bool, str | None, bool]:
    """Returns (delivered, error, transient). A missing contact point is permanent; a simulated gateway fault is transient."""
    if SIM_FAILS.get(ch, 0) > 0:
        SIM_FAILS[ch] -= 1
        return False, "The gateway did not answer", True
    if ch == "webhook":
        return True, None, False
    dest = await _contact(s, u, ch)
    if not dest:
        return False, "No verified contact point for this channel", False
    await notifications.send(s, ch, dest, f"{title}\n\n{body}" if body and ch == "email" else (title if ch in ("sms", "push", "voice") else (body or title)), subject=f"[Demo Bank] {title}" if ch == "email" else None, user_id=u.id, company_id=ev.company_id)
    return True, None, False


async def _in_app(s: AsyncSession, ev: AlertEvent) -> None:
    a = Alert(id=uuid7(), user_id=ev.user_id, company_id=ev.company_id, type_code=ev.definition_key, severity={"warning": "warning", "critical": "critical"}.get(ev.severity, "info"), title=ev.title, body=ev.body, link=ev.link, dedupe_key=f"a2:{ev.id}")
    s.add(a)
    ev.in_app_alert_id = a.id
    s.add(AlertAttempt(id=uuid7(), alert_event_id=ev.id, channel="in_app", attempt=1, status="delivered", definition_key=ev.definition_key))
    s.add(NotificationDelivery(id=uuid7(), alert_id=a.id, channel="in_app", status="delivered"))


async def deliver(s: AsyncSession, ev: AlertEvent, d: dict, channels: list[str], now: datetime, facts: dict, start_at: int = 0, prior_attempt: int = 0) -> None:
    """In-app always (the bell). Then the first external channel that works: a failure that may pass is retried with backoff, a permanent one falls back at once."""
    u = await s.get(User, ev.user_id)
    if ev.in_app_alert_id is None and "in_app" in channels or ev.in_app_alert_id is None and d.get("mandatory"):
        await _in_app(s, ev)
    ext = [c for c in channels if c != "in_app"]
    prev = None
    for i, ch in enumerate(ext[start_at:], start=start_at):
        title, body = render(d, ch, facts)
        n = prior_attempt if i == start_at else 0
        while True:
            n += 1
            ok, err, transient = await _send_one(s, ev, ch, u, title, body)
            if ok:
                s.add(AlertAttempt(id=uuid7(), alert_event_id=ev.id, channel=ch, attempt=n, status="delivered", at=now, fallback_of=prev, definition_key=ev.definition_key))
                return
            if transient and n < MAX_ATTEMPTS:
                s.add(AlertAttempt(id=uuid7(), alert_event_id=ev.id, channel=ch, attempt=n, status="retry", error=err, at=now, next_attempt_at=now + timedelta(minutes=BACKOFF_MIN[n - 1]), fallback_of=prev, definition_key=ev.definition_key))
                return  # the retry job picks it up
            s.add(AlertAttempt(id=uuid7(), alert_event_id=ev.id, channel=ch, attempt=n, status="failed", error=err, at=now, fallback_of=prev, definition_key=ev.definition_key))
            break
        prev = ch


async def create(s: AsyncSession, d: dict, ev_src: BizEvent | None, user_id: str, facts: dict, now: datetime, company_id: str | None = None) -> AlertEvent | None:
    """One alert for one user: opt-out, merge, quiet hours, digest, then delivery."""
    key = d["key"]
    mandatory = bool(d.get("mandatory"))
    urgent = bool(d.get("urgent")) or d.get("severity") == "critical"
    pref, default = await prefs_for(s, user_id, key)
    params = {**(d.get("params") or {}), **((pref.params_json if pref else None) or {})}
    if not filter_match(d, facts, params):
        return None
    cid = company_id or facts.get("company_id")
    title, body = render(d, "in_app", {**params, **facts})
    base = dict(definition_key=key, user_id=user_id, company_id=cid, severity=d.get("severity", "info"), category=d.get("category", "general"), mandatory=mandatory, title=title[:200], body=body, link=facts.get("link") or None, source_event_id=ev_src.id if ev_src else None)
    if d.get("subscribable") and not mandatory and not (pref and pref.enabled):
        if pref is not None and not pref.enabled:  # an explicit opt-out is counted for the report
            row = AlertEvent(id=uuid7(), **base, subject_key=str(facts.get("subject_id") or "")[:80], status="opted_out", first_at=now, last_at=now)
            s.add(row)
            return row
        return None
    subj = str(facts.get("subject_id") or facts.get("type") or "")[:80]
    window = now - timedelta(minutes=int(d.get("dedupe_minutes", 30)))
    dup = await s.scalar(select(AlertEvent).where(AlertEvent.definition_key == key, AlertEvent.user_id == user_id, AlertEvent.subject_key == subj, AlertEvent.last_at >= window, AlertEvent.status.in_(("sent", "held", "digest"))).order_by(AlertEvent.last_at.desc()).limit(1))
    if dup is not None:  # SAM-291: merged with a count, not sent again
        dup.count += 1
        dup.last_at = now
        dup.title = f"{title} ({dup.count} times)"[:200]
        if dup.in_app_alert_id:
            a = await s.get(Alert, dup.in_app_alert_id)
            if a:
                a.title = dup.title
        return dup
    ev = AlertEvent(id=uuid7(), **base, subject_key=subj, first_at=now, last_at=now, status="sent")
    s.add(ev)
    await s.flush()
    chans = list((pref.channels_json if pref and pref.channels_json else None) or (default.channels_json if default and default.channels_json else None) or d.get("default_channels") or ["in_app"])
    if mandatory and "in_app" not in chans:
        chans = ["in_app", *chans]
    if not urgent:
        qp = pref if pref and pref.quiet_start else default
        until = quiet_until(now, qp.quiet_start, qp.quiet_end, qp.tz) if qp else None
        if until:
            ev.status, ev.held_until = "held", until
            return ev
        dg = (pref.digest if pref and pref.digest else None) or (default.digest if default else None)
        if dg in ("hourly", "daily") and not mandatory:
            ev.status, ev.digest_due = "digest", digest_boundary(now, dg, (pref or default).tz if (pref or default) else None)
            return ev
    await deliver(s, ev, d, chans, now, facts)
    return ev


# ---- the engine --------------------------------------------------------------------------------------
async def process(s: AsyncSession, now: datetime | None = None, limit: int = 500) -> dict:
    """BJ-46: read new events, create alerts, release held ones, retry failed sends, and send digests."""
    now = now or utcnow()
    defs = await definitions(s)
    cur = await s.get(AlertCursor, "alerts")
    if cur is None:
        first = await s.scalar(select(func.min(BizEvent.recorded_at)))
        cur = AlertCursor(name="alerts", recorded_at=(first or now) - timedelta(seconds=1))
        s.add(cur)
        await s.flush()
    evs = (await s.scalars(select(BizEvent).where(BizEvent.recorded_at > cur.recorded_at).order_by(BizEvent.recorded_at, BizEvent.id).limit(limit))).all()
    made = merged = 0
    for ev in evs:
        facts = facts_of(ev)
        for d in defs.values():
            if not trigger_match(d, ev.type):
                continue
            for uid in await audience(s, d, ev):
                before = await s.scalar(select(func.count()).select_from(AlertEvent))
                row = await create(s, d, ev, uid, facts, now)
                if row is not None:
                    await s.flush()
                    after = await s.scalar(select(func.count()).select_from(AlertEvent))
                    made += 1 if after > before else 0
                    merged += 1 if after == before else 0
        cur.recorded_at = ev.recorded_at
        cur.event_id = ev.id
    released = await release_held(s, defs, now)
    retried = await retry_due(s, defs, now)
    digests = await send_digests(s, defs, now)
    return {"events_read": len(evs), "alerts_made": made, "merged": merged, "released": released, "retried": retried, "digests": digests}


async def release_held(s: AsyncSession, defs: dict, now: datetime) -> int:
    n = 0
    for ev in (await s.scalars(select(AlertEvent).where(AlertEvent.status == "held", AlertEvent.held_until <= now))).all():
        d = defs.get(ev.definition_key)
        if d is None:
            continue
        pref, default = await prefs_for(s, ev.user_id, ev.definition_key)
        chans = list((pref.channels_json if pref and pref.channels_json else None) or (default.channels_json if default and default.channels_json else None) or d.get("default_channels") or ["in_app"])
        ev.status, ev.held_until = "sent", None
        await deliver(s, ev, d, chans, now, {"type": ev.definition_key})
        n += 1
    return n


async def retry_due(s: AsyncSession, defs: dict, now: datetime) -> int:
    n = 0
    for a in (await s.scalars(select(AlertAttempt).where(AlertAttempt.status == "retry", AlertAttempt.next_attempt_at <= now))).all():
        ev = await s.get(AlertEvent, a.alert_event_id)
        d = defs.get(a.definition_key)
        if ev is None or d is None:
            a.status = "failed"
            continue
        pref, default = await prefs_for(s, ev.user_id, ev.definition_key)
        chans = list((pref.channels_json if pref and pref.channels_json else None) or (default.channels_json if default and default.channels_json else None) or d.get("default_channels") or ["in_app"])
        ext = [c for c in chans if c != "in_app"]
        a.status = "failed"  # this try is closed (its planned time stays on the row as history); deliver() records the next one
        a.error = (a.error or "") + " (retried)"
        await deliver(s, ev, d, chans, now, {"type": ev.definition_key}, start_at=ext.index(a.channel) if a.channel in ext else 0, prior_attempt=a.attempt)
        n += 1
    return n


async def send_digests(s: AsyncSession, defs: dict, now: datetime) -> int:
    due = (await s.scalars(select(AlertEvent).where(AlertEvent.status == "digest", AlertEvent.digest_due <= now))).all()
    by: dict[str, list[AlertEvent]] = defaultdict(list)
    for e in due:
        by[e.user_id].append(e)
    for uid, rows in by.items():
        u = await s.get(User, uid)
        lines = [f"{r.title} ({r.last_at.strftime('%H:%M')})" for r in rows]
        title = f"{len(rows)} alert{'s' if len(rows) != 1 else ''} in your digest"
        a = Alert(id=uuid7(), user_id=uid, company_id=rows[0].company_id, type_code="digest", severity="info", title=title, body="\n".join(lines), dedupe_key=f"a2d:{uid}:{now:%Y%m%d%H}")
        s.add(a)
        pref, default = await prefs_for(s, uid, "*")
        chans = [c for c in ((default.channels_json if default and default.channels_json else None) or ["in_app", "email"]) if c != "in_app"]
        for ch in chans[:1]:
            dest = await _contact(s, u, ch)
            if dest:
                await notifications.send(s, ch, dest, title + "\n\n" + "\n".join(lines), subject=f"[Demo Bank] {title}" if ch == "email" else None, user_id=uid, company_id=rows[0].company_id)
        for r in rows:
            r.status = "digested"
            s.add(AlertAttempt(id=uuid7(), alert_event_id=r.id, channel="digest", attempt=1, status="delivered", at=now, definition_key=r.definition_key))
    return len(by)


# ---- preview (SAM-293) -------------------------------------------------------------------------------
async def preview(s: AsyncSession, d: dict, days: int = 30, now: datetime | None = None) -> dict:
    """How many alerts this definition would have sent in the last N days, and to whom. Reads events only; nothing is created."""
    d = validate_definition(dict(d))
    now = now or utcnow()
    evs = (await s.scalars(select(BizEvent).where(BizEvent.recorded_at >= now - timedelta(days=days)).order_by(BizEvent.recorded_at))).all()
    per_user: dict[str, int] = defaultdict(int)
    by_day: dict[str, int] = defaultdict(int)
    seen: dict[tuple, datetime] = {}
    matched = 0
    for ev in evs:
        if not trigger_match(d, ev.type):
            continue
        facts = facts_of(ev)
        if not filter_match(d, facts):
            continue
        matched += 1
        for uid in await audience(s, d, ev):
            subj = str(facts.get("subject_id") or facts.get("type") or "")
            k = (uid, subj)
            if k in seen and ev.recorded_at - seen[k] <= timedelta(minutes=int(d.get("dedupe_minutes", 30))):
                continue
            seen[k] = ev.recorded_at
            per_user[uid] += 1
            by_day[ev.recorded_at.date().isoformat()] += 1
    names = {u.id: u.display_name for u in (await s.scalars(select(User).where(User.id.in_(list(per_user) or ["-"])))).all()}
    return {"days": days, "events_matched": matched, "alerts": sum(per_user.values()), "recipients": len(per_user), "by_user": sorted(({"user": names.get(u, u), "alerts": n} for u, n in per_user.items()), key=lambda r: -r["alerts"])[:20],
            "by_day": [{"day": k, "alerts": v} for k, v in sorted(by_day.items())]}
