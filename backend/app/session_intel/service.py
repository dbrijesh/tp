"""Session intelligence (SAM-166..175): turn signals into four scores and an overall one, detect impossible travel and hijack, decide with the policy core, and apply the result."""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import geo
from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.identity import Company, Device, LoginEvent, User, UserSession
from app.models.session_intel import SessionAction, SessionBulkRequest, SessionSignal
from app.policy import store
from app.risk import port as risk

SIGNALS = ("emulator", "remote_access_tool", "vpn_proxy", "rooted_jailbroken", "automation_framework", "impossible_travel", "hijack")
MAX_KMH = 900.0
BULK_APPROVAL_OVER = 50
STRICTNESS = {"allow": 0, "notify": 1, "require_approval": 2, "step_up": 3, "hold": 4, "deny": 5}
BEHAVIOUR_FEATURES = ("typing_cv", "pointer_entropy", "nav_speed_ms")
NOTICES = {
    "terminate_lock": "We ended your session and locked your sign-in because it looked unsafe. Contact your company administrator or the bank to unlock it.",
    "terminate": "We ended your session because it looked unsafe. Sign in again. If this keeps happening, contact your company administrator.",
    "terminate_all": "We ended all your sessions because one was used from a different device. Sign in again and check your devices.",
    "restrict": "This session is view-only because we could not trust the device. Sign in on a trusted device to make changes.",
    "step_up": "Please confirm it is you with your passkey or phone before continuing.",
}


# ---- pure detection -----------------------------------------------------------------------------------------------------------------------
def impossible_travel(prev_geo: dict | None, prev_at: datetime | None, cur_geo: dict | None, cur_at: datetime) -> dict | None:
    """SAM-170: farther apart than 900 km/h allows in the time between the two events. Returns the evidence or None."""
    if not prev_geo or not cur_geo or prev_at is None or prev_geo.get("lat") is None or cur_geo.get("lat") is None:
        return None
    km = geo.distance_km(prev_geo, cur_geo)
    hours = max((cur_at - prev_at).total_seconds() / 3600.0, 1 / 60)  # under a minute counts as a minute so a tiny gap does not divide by zero
    if km >= 50 and km / hours > MAX_KMH:
        return {"km": round(km), "hours": round(hours, 2), "kmh": round(km / hours), "from": prev_geo.get("city") or prev_geo.get("country"), "to": cur_geo.get("city") or cur_geo.get("country")}
    return None


def ip_block(ip: str | None) -> str:
    """The /24 of an IPv4 address (or the first four groups of IPv6): a change inside a session is a hijack hint, a move within the block is not."""
    if not ip:
        return ""
    if ":" in ip:
        return ":".join(ip.split(":")[:4])
    return ".".join(ip.split(".")[:3])


def hijack_evidence(session_fp: str | None, session_ip: str | None, fp: str | None, ip: str | None) -> dict | None:
    """SAM-171: the fingerprint changed inside the session, or the session was used from a different IP block together with a different fingerprint."""
    if fp and session_fp and fp != session_fp:
        return {"reason": "device_changed", "ip_changed": ip_block(ip) != ip_block(session_ip)}
    return None


def deviation(sample: dict, history: list[dict]) -> float:
    """SAM-194: the largest z-score of the sample against the user's own last sessions on this device type. Needs five samples; fewer means no opinion (0)."""
    worst = 0.0
    for f in BEHAVIOUR_FEATURES:
        xs = [float(h[f]) for h in history if h.get(f) is not None]
        if len(xs) < 5 or sample.get(f) is None:
            continue
        mu, sd = statistics.fmean(xs), statistics.pstdev(xs)
        sd = max(sd, abs(mu) * 0.05, 1e-6)  # a user who is very steady should not make every small change look huge
        worst = max(worst, abs(float(sample[f]) - mu) / sd)
    return round(worst, 2)


def combine(parts: dict[str, int]) -> int:
    """The overall session risk: the worst part plus a quarter of the others, capped at 100."""
    vals = sorted(parts.values(), reverse=True)
    return min(100, vals[0] + round(0.25 * sum(vals[1:]))) if vals else 0


# ---- facts and scores ---------------------------------------------------------------------------------------------------------------------
async def _signals(s: AsyncSession, session_id: str, since: datetime | None = None) -> list[SessionSignal]:
    q = select(SessionSignal).where(SessionSignal.session_id == session_id).order_by(SessionSignal.at, SessionSignal.id)
    if since:
        q = q.where(SessionSignal.at >= since)
    return list((await s.scalars(q)).all())


async def facts_for(s: AsyncSession, sess: UserSession) -> dict:
    sigs = await _signals(s, sess.id)
    f: dict = {k: False for k in SIGNALS}
    f.update(new_device=False, bad_reputation=bool((sess.geo_json or {}).get("bad_reputation")), new_country=False, behaviour_deviation=0.0, paste_sensitive=0)
    dev = await s.get(Device, sess.device_id) if sess.device_id else None
    if dev and (utcnow() - dev.first_seen).total_seconds() < 600 and not dev.trusted:
        f["new_device"] = True
    last_behaviour: dict = {}
    for x in sigs:
        if x.signal in SIGNALS:
            f[x.signal] = True
        if x.signal == "behaviour":
            last_behaviour = x.value_json
            f["paste_sensitive"] += int(x.value_json.get("paste_sensitive") or 0)
    for k in BEHAVIOUR_FEATURES:
        if last_behaviour.get(k) is not None:
            f[k] = last_behaviour[k]
    if last_behaviour:
        f["behaviour_deviation"] = last_behaviour.get("deviation", 0.0)
    return f


async def score_session(s: AsyncSession, sess: UserSession) -> dict:
    """SAM-166: device, location, behaviour and bot scores with reasons, plus the overall."""
    f = await facts_for(s, sess)
    parts = {"device": risk.score("session_device", f), "location": risk.score("session_location", f), "behaviour": risk.score("session_behaviour", f), "bot": risk.score("session_bot", f)}
    overall = combine({k: v["score"] for k, v in parts.items()})
    return {"overall": overall, "band": "critical" if overall >= 75 else "high" if overall >= 50 else "medium" if overall >= 25 else "low", "parts": {k: {"score": v["score"], "band": v["band"], "reasons": [r["label"] for r in v["reasons"]]} for k, v in parts.items()}, "facts": f}


# ---- recording and deciding ---------------------------------------------------------------------------------------------------------------
async def record_signal(s: AsyncSession, sess: UserSession, signal: str, value: dict | None = None, source: str = "provider") -> SessionSignal:
    u = await s.get(User, sess.user_id)
    x = SessionSignal(id=uuid7(), session_id=sess.id, user_id=sess.user_id, company_id=u.company_id if u else None, signal=signal, value_json=value or {}, source=source)
    s.add(x)
    await s.flush()
    return x


async def _decide(s: AsyncSession, sess: UserSession, signal: str, overall: int, action: str | None, sensitive: bool) -> tuple[str, list[dict], list[str], list[str]]:
    """Evaluate both session policies and keep the strictest answer."""
    facts = {"signal": signal, "session_risk": overall, "action": action or "browse", "sensitive": sensitive}
    best, obligations, reasons, rules = "allow", [], [], []
    for key in ("session.risk_actions", "session.signal_actions"):
        d = await store.decide(s, key, facts, "session", sess.id)
        if STRICTNESS.get(d.decision, 0) > STRICTNESS[best]:
            best = d.decision
        if d.decision != "allow":
            obligations += d.obligations
            reasons += d.reasons
            rules += d.matched_rules
    return best, obligations, reasons, rules


async def _act(s: AsyncSession, sess: UserSession, action: str, trigger: str, reasons: list[str], actor: str | None = None) -> SessionAction:
    u = await s.get(User, sess.user_id)
    a = SessionAction(id=uuid7(), session_id=sess.id, user_id=sess.user_id, company_id=u.company_id if u else None, action=action, trigger=trigger, reasons_json=reasons, notice=NOTICES.get(action), actor_id=actor)
    s.add(a)
    await audit(s, None, "session.action_" + action, "user_session", sess.id, after={"trigger": trigger, "reasons": reasons[:3]}, reason=(reasons[0] if reasons else trigger), company_id=a.company_id,
                actor_type="system" if not actor else None, actor_user_id=actor)
    return a


async def apply(s: AsyncSession, sess: UserSession, obligations: list[dict], trigger: str, reasons: list[str]) -> list[SessionAction]:
    """SAM-172: carry out what the policy decided. Several obligations can apply; the heaviest one sets the notice."""
    kinds = [o.get("type") for o in obligations]
    out: list[SessionAction] = []
    if "terminate_all_user_sessions" in kinds:
        for x in (await s.scalars(select(UserSession).where(UserSession.user_id == sess.user_id, UserSession.revoked_at.is_(None)))).all():
            x.revoked_at = utcnow()
        out.append(await _act(s, sess, "terminate_all", trigger, reasons))
    elif "terminate_session" in kinds or "lock_user" in kinds:
        sess.revoked_at = utcnow()
        if "lock_user" in kinds:
            u = await s.get(User, sess.user_id)
            if u and u.status == "active":
                u.status = "locked"
            out.append(await _act(s, sess, "terminate_lock", trigger, reasons))
        else:
            out.append(await _act(s, sess, "terminate", trigger, reasons))
    elif "restrict_session" in kinds:
        if not await is_restricted(s, sess.id):
            out.append(await _act(s, sess, "restrict", trigger, reasons))
    elif "step_up" in kinds or "block_release_until_step_up" in kinds:
        out.append(await _act(s, sess, "step_up", trigger, reasons))
    return out


async def evaluate(s: AsyncSession, sess: UserSession, action: str | None = None, sensitive: bool = False) -> dict:
    """Score the session and decide. Every signal the session has is considered, so a restriction applied by one signal is not forgotten when a new one arrives."""
    sc = await score_session(s, sess)
    sess.risk_score = min(1000, sc["overall"] * 10)  # existing session risk column uses a 0-1000 scale
    active = [k for k in SIGNALS if sc["facts"].get(k)] or ["none"]
    best, all_ob, all_reasons, all_rules, trigger = "allow", [], [], [], "risk"
    for sig in active:
        dec, ob, reasons, rules = await _decide(s, sess, sig, sc["overall"], action, sensitive)
        if STRICTNESS[dec] > STRICTNESS[best]:
            best, trigger = dec, sig
        all_ob += ob
        all_reasons += reasons
        all_rules += rules
    seen, dedup = set(), []
    for o in all_ob:
        k = (o.get("type"), o.get("method"))
        if k not in seen:
            seen.add(k)
            dedup.append(o)
    actions = await apply(s, sess, dedup, trigger, list(dict.fromkeys(all_reasons))) if best != "allow" else []
    return {"decision": best, "risk": sc, "actions": [{"action": a.action, "notice": a.notice, "trigger": a.trigger} for a in actions], "ended": sess.revoked_at is not None}


async def is_restricted(s: AsyncSession, session_id: str) -> bool:
    return bool(await s.scalar(select(func.count()).select_from(SessionAction).where(SessionAction.session_id == session_id, SessionAction.action == "restrict")))


# ---- the behaviour feed and detection on a heartbeat -------------------------------------------------------------------------------------------
async def heartbeat(s: AsyncSession, sess: UserSession, features: dict, fingerprint: str | None, ip: str | None) -> dict:
    """SAM-169: the page sends behaviour features every 30 seconds with its device fingerprint. We compare with the user's baseline and with the session's own device, then decide."""
    dev = await s.get(Device, sess.device_id) if sess.device_id else None
    hj = hijack_evidence(dev.fingerprint_hash if dev else None, sess.ip, fingerprint, ip)
    if hj:
        await record_signal(s, sess, "hijack", hj, "detector")
    clean = {k: features.get(k) for k in (*BEHAVIOUR_FEATURES, "paste_sensitive") if features.get(k) is not None}
    if clean:
        hist = [x.value_json for x in (await s.scalars(select(SessionSignal).where(SessionSignal.user_id == sess.user_id, SessionSignal.signal == "behaviour", SessionSignal.session_id != sess.id)
                                                         .order_by(SessionSignal.at.desc()).limit(30))).all()]
        await record_signal(s, sess, "behaviour", {**clean, "deviation": deviation(clean, hist)}, "behaviour")
    res = await evaluate(s, sess)
    res["restricted"] = await is_restricted(s, sess.id)
    res["notice"] = next((a["notice"] for a in res["actions"] if a["notice"]), NOTICES["restrict"] if res["restricted"] else None)
    return res


async def detect_at_login(s: AsyncSession, sess: UserSession, user_agent: str | None, prev_geo: dict | None, prev_at: datetime | None) -> dict:
    """Run at sign-in: the simulated device intelligence provider reads the user agent, and travel is checked against the previous sign-in."""
    ua = (user_agent or "").lower()
    for needle, sig in (("emulator", "emulator"), ("headless", "automation_framework"), ("selenium", "automation_framework"), ("playwright", "automation_framework"), ("rooted", "rooted_jailbroken"), ("anydesk", "remote_access_tool"), ("vpn", "vpn_proxy")):
        if needle in ua:
            await record_signal(s, sess, sig, {"user_agent": user_agent}, "provider")
    t = impossible_travel(prev_geo, prev_at, sess.geo_json, utcnow())
    if t:
        await record_signal(s, sess, "impossible_travel", t, "detector")
    return await evaluate(s, sess)


# ---- views and staff actions ---------------------------------------------------------------------------------------------------------------
async def live(s: AsyncSession, company_ids: list[str] | None, min_risk: int = 0, limit: int = 200) -> list[dict]:
    q = select(UserSession, User).join(User, User.id == UserSession.user_id).where(UserSession.revoked_at.is_(None), User.user_type == "client").order_by(UserSession.last_seen_at.desc()).limit(limit)
    if company_ids is not None:
        q = q.where(User.company_id.in_(company_ids))
    out = []
    for sess, u in (await s.execute(q)).all():
        sc = await score_session(s, sess)
        if sc["overall"] < min_risk:
            continue
        dev = await s.get(Device, sess.device_id) if sess.device_id else None
        co = await s.get(Company, u.company_id) if u.company_id else None
        out.append({"id": sess.id, "user_id": u.id, "user": u.display_name, "company_id": u.company_id, "company": co.name if co else None, "started": sess.created_at.isoformat(), "last_seen": sess.last_seen_at.isoformat(),
                    "device": {"label": dev.label if dev else None, "trusted": bool(dev and dev.trusted), "os": (dev.info_json or {}).get("os") if dev else None, "browser": (dev.info_json or {}).get("browser") if dev else None},
                    "location": {"city": (sess.geo_json or {}).get("city"), "country": (sess.geo_json or {}).get("country")}, "ip": sess.ip, "restricted": await is_restricted(s, sess.id),
                    "scores": {k: v["score"] for k, v in sc["parts"].items()}, "overall": sc["overall"], "band": sc["band"]})
    return sorted(out, key=lambda r: -r["overall"])


async def detail(s: AsyncSession, session_id: str) -> dict:
    sess = await s.get(UserSession, session_id)
    if not sess:
        raise AppError("NOT_FOUND", "Session not found.")
    sc = await score_session(s, sess)
    acts = (await s.scalars(select(SessionAction).where(SessionAction.session_id == session_id).order_by(SessionAction.at))).all()
    sigs = await _signals(s, session_id)
    from app.models.bank_admin import PolicyDecision

    decs = (await s.scalars(select(PolicyDecision).where(PolicyDecision.subject_type == "session", PolicyDecision.subject_id == session_id).order_by(PolicyDecision.at.desc()).limit(20))).all()
    return {"id": sess.id, "ended": sess.revoked_at is not None, "scores": {k: v for k, v in sc["parts"].items()}, "overall": sc["overall"], "band": sc["band"],
            "trail": sorted([{"at": x.at.isoformat(), "kind": "signal", "what": x.signal, "source": x.source, "value": x.value_json} for x in sigs if x.signal != "behaviour"] +
                            [{"at": a.at.isoformat(), "kind": "action", "what": a.action, "source": a.trigger, "value": {"reasons": a.reasons_json, "notice": a.notice}} for a in acts], key=lambda r: r["at"]),
            "decisions": [{"at": d.at.isoformat(), "policy_version": d.policy_version, "decision": d.decision, "matched_rule": d.matched_rule, "facts": d.facts_json} for d in decs]}


async def terminate(s: AsyncSession, ctx, sess: UserSession, reason: str, lock: bool = False) -> SessionAction:  # noqa: ANN001
    if len((reason or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why the session is being ended.")
    sess.revoked_at = utcnow()
    if lock:
        u = await s.get(User, sess.user_id)
        if u and u.status == "active":
            u.status = "locked"
    return await _act(s, sess, "terminate_lock" if lock else "terminate", "staff", [reason], actor=ctx.user_id)


async def select_sessions(s: AsyncSession, scope: str, params: dict, company_ids: list[str] | None) -> list[UserSession]:
    """Sessions an operation would end. `rule` takes a minimum score on one part (for example bot 80) and an optional window in minutes."""
    q = select(UserSession).join(User, User.id == UserSession.user_id).where(UserSession.revoked_at.is_(None), User.user_type == "client")
    if company_ids is not None:
        q = q.where(User.company_id.in_(company_ids))
    if scope == "user":
        q = q.where(UserSession.user_id == params.get("user_id"))
    elif scope == "company":
        q = q.where(User.company_id == params.get("company_id"))
    elif scope == "rule":
        since = utcnow() - timedelta(minutes=int(params.get("window_minutes") or 60))
        q = q.where(UserSession.last_seen_at >= since)
    else:
        raise AppError("VALIDATION_ERROR", "Choose user, company or rule.")
    rows = list((await s.scalars(q)).all())
    if scope == "rule":
        part, min_score = params.get("part", "overall"), int(params.get("min_score") or 80)
        keep = []
        for x in rows:
            sc = await score_session(s, x)
            if (sc["overall"] if part == "overall" else sc["parts"][part]["score"]) >= min_score:
                keep.append(x)
        rows = keep
    return rows


async def bulk_preview(s: AsyncSession, scope: str, params: dict, company_ids: list[str] | None) -> dict:
    rows = await select_sessions(s, scope, params, company_ids)
    sample = []
    for x in rows[:5]:
        u = await s.get(User, x.user_id)
        sample.append({"id": x.id, "user": u.display_name if u else None, "last_seen": x.last_seen_at.isoformat()})
    return {"count": len(rows), "sample": sample, "needs_second_approval": len(rows) > BULK_APPROVAL_OVER}


async def bulk_request(s: AsyncSession, ctx, scope: str, params: dict, reason: str, company_ids: list[str] | None) -> SessionBulkRequest:  # noqa: ANN001
    if len((reason or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why these sessions are being ended.")
    n = len(await select_sessions(s, scope, params, company_ids))
    if n == 0:
        raise AppError("VALIDATION_ERROR", "No sessions match, so there is nothing to end.")
    r = SessionBulkRequest(id=uuid7(), scope=scope, params_json=params, count=n, reason=reason, requested_by=ctx.user_id, status="pending" if n > BULK_APPROVAL_OVER else "approved")
    s.add(r)
    await audit(s, ctx, "session.bulk_requested", "session_bulk_request", r.id, after={"scope": scope, "count": n}, reason=reason)
    return r


async def bulk_run(s: AsyncSession, ctx, request_id: str, company_ids: list[str] | None) -> dict:  # noqa: ANN001
    r = await s.get(SessionBulkRequest, request_id)
    if not r:
        raise AppError("NOT_FOUND", "Request not found.")
    if r.status == "pending":
        raise AppError("CONFLICT", "A second person must approve this first: it ends more than 50 sessions.")
    if r.status != "approved":
        raise AppError("CONFLICT", "This request is already " + r.status + ".")
    rows = await select_sessions(s, r.scope, r.params_json, company_ids)
    for x in rows:
        x.revoked_at = utcnow()
        await _act(s, x, "terminate", "staff", [r.reason], actor=ctx.user_id)
    r.status = "done"
    await audit(s, ctx, "session.bulk_done", "session_bulk_request", r.id, after={"ended": len(rows)}, reason=r.reason)
    return {"ended": len(rows)}


async def bulk_approve(s: AsyncSession, ctx, request_id: str) -> SessionBulkRequest:  # noqa: ANN001
    r = await s.get(SessionBulkRequest, request_id)
    if not r or r.status != "pending":
        raise AppError("CONFLICT", "Only a pending request can be approved.")
    if r.requested_by == ctx.user_id:
        raise AppError("FORBIDDEN", "A second person must approve this. Ask a colleague.", status=403)
    r.status, r.approved_by = "approved", ctx.user_id
    await audit(s, ctx, "session.bulk_approved", "session_bulk_request", r.id, after={"count": r.count})
    return r
