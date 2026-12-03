"""Alert engine: resolves recipients/subscriptions/thresholds, dedupes, delivers via channels (ALRT-01..08)."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.models.comms import Alert, AlertSubscription, AlertType, ContactPoint, NotificationDelivery
from app.models.entitlements import Role, UserRole
from app.models.identity import User
from app.models.platform import WebhookDelivery, WebhookSubscription
from app.simulators import notifications

DEDUPE_WINDOW = timedelta(minutes=30)


async def _admins(s: AsyncSession, company_id: str) -> list[str]:
    rows = (await s.execute(select(UserRole.user_id).join(Role, Role.id == UserRole.role_id).join(User, User.id == UserRole.user_id)
                            .where(Role.name == "Company Administrator", User.company_id == company_id, User.status == "active"))).all()
    return [r[0] for r in rows]


def _matches(params: dict, extra: dict) -> bool:
    """Evaluate subscription thresholds against the event facts."""
    for k, v in (params or {}).items():
        if v in (None, "", []):
            continue
        if k == "account_id" and extra.get("account_id") and extra["account_id"] != v:
            return False
        if k in ("threshold",) and extra.get("amount") is not None:
            continue  # handled by balance alert callers
        if k == "min_amount" and extra.get("amount") is not None and Decimal(str(extra["amount"])) < Decimal(str(v)):
            return False
        if k == "counterparty" and extra.get("counterparty") and str(v).lower() not in str(extra["counterparty"]).lower():
            return False
        if k == "bai_code" and extra.get("bai_code") and extra["bai_code"] != v:
            return False
        if k == "check_number" and extra.get("check_number") and extra["check_number"] != v:
            return False
    return True


async def _contact(s: AsyncSession, user: User, kind: str) -> str | None:
    cps = (await s.scalars(select(ContactPoint).where(ContactPoint.user_id == user.id, ContactPoint.type == kind))).all()
    verified = [c for c in cps if c.verified_at and c.opted_in]
    if verified:
        return verified[0].value
    if cps:  # registered but not verified/opted-in -> not deliverable
        return None
    return user.email if kind == "email" else user.mobile if kind in ("sms", "voice") else f"push:{user.login_id}" if kind == "push" else None


def _in_quiet_hours(q: dict | None) -> bool:
    if not q or not q.get("start") or not q.get("end"):
        return False
    now = clock.bank_now().strftime("%H:%M")
    s_, e_ = q["start"], q["end"]
    return (s_ <= now < e_) if s_ <= e_ else (now >= s_ or now < e_)


async def emit(s: AsyncSession, type_code: str, company_id: str | None, *, title: str, body: str | None = None,
               link: str | None = None, user_id: str | None = None, user_ids: list[str] | None = None, severity: str | None = None,
               dedupe_key: str | None = None, extra: dict[str, Any] | None = None, force_channels: list[str] | None = None) -> list[Alert]:
    """Create alerts for the right users and deliver them. Safe to call inside any transaction."""
    extra = extra or {}
    at = await s.get(AlertType, type_code)
    sev = severity or (at.severity if at else "info")
    targets: list[tuple[str, AlertSubscription | None]] = []
    explicit = ([user_id] if user_id else []) + (user_ids or [])
    if explicit:
        for uid in dict.fromkeys(explicit):
            sub = await s.scalar(select(AlertSubscription).where(AlertSubscription.user_id == uid, AlertSubscription.alert_type_code == type_code))
            targets.append((uid, sub))
    elif company_id:
        subs = (await s.scalars(select(AlertSubscription).where(AlertSubscription.company_id == company_id,
                                                                 AlertSubscription.alert_type_code == type_code,
                                                                 AlertSubscription.enabled.is_(True)))).all()
        for sub in subs:
            if _matches(sub.params_json or {}, extra):
                targets.append((sub.user_id, sub))
        if not targets and at and (at.mandatory or at.severity == "critical"):
            targets = [(uid, None) for uid in await _admins(s, company_id)]
    out: list[Alert] = []
    for uid, sub in targets:
        user = await s.get(User, uid)
        if user is None or user.status != "active":
            continue
        if sub is not None and not sub.enabled and not (at and at.mandatory):
            continue
        if dedupe_key:
            since = utcnow() - DEDUPE_WINDOW
            dup = await s.scalar(select(Alert.id).where(Alert.user_id == uid, Alert.dedupe_key == dedupe_key, Alert.created_at > since).limit(1))
            if dup:
                continue
        alert = Alert(id=uuid7(), user_id=uid, company_id=company_id or user.company_id, type_code=type_code, severity=sev, title=title,
                      body=body, link=link, dedupe_key=dedupe_key)
        s.add(alert)
        await s.flush()
        channels = list((sub.channels_json if sub else None) or ["in_app"])
        if force_channels:
            channels = list(dict.fromkeys(channels + force_channels))
        if (at and at.mandatory) or sev == "critical":
            channels = list(dict.fromkeys(channels + ["in_app", "email"]))  # critical security alerts cannot be switched off
        quiet = _in_quiet_hours(sub.quiet_hours_json if sub else None) and sev != "critical" and not (at and at.mandatory)
        for ch in channels:
            if ch == "in_app":
                s.add(NotificationDelivery(id=uuid7(), alert_id=alert.id, channel="in_app", status="delivered", destination=user.login_id))
                continue
            if quiet:
                s.add(NotificationDelivery(id=uuid7(), alert_id=alert.id, channel=ch, status="suppressed", error="Quiet hours"))
                continue
            if ch == "webhook":
                await _queue_webhooks(s, alert, company_id or user.company_id)
                s.add(NotificationDelivery(id=uuid7(), alert_id=alert.id, channel="webhook", status="sent"))
                continue
            dest = await _contact(s, user, ch)
            if not dest:
                s.add(NotificationDelivery(id=uuid7(), alert_id=alert.id, channel=ch, status="failed",
                                           error="No verified contact point for this channel"))
                continue
            text = f"{title}\n\n{body}" if body and ch == "email" else (title if ch in ("sms", "push", "voice") else body or title)
            await notifications.send(s, ch, dest, text, subject=f"[Demo Bank] {title}" if ch == "email" else None, user_id=uid,
                                     company_id=alert.company_id, alert_id=alert.id)
            s.add(NotificationDelivery(id=uuid7(), alert_id=alert.id, channel=ch, status="delivered", destination=dest))
        out.append(alert)
        bus.publish("alert.created", {"company_id": alert.company_id, "user_id": uid, "alert_id": alert.id, "type": type_code, "title": title,
                                      "severity": sev})
    return out


async def _queue_webhooks(s: AsyncSession, alert: Alert, company_id: str | None) -> None:
    if not company_id:
        return
    subs = (await s.scalars(select(WebhookSubscription).where(WebhookSubscription.company_id == company_id, WebhookSubscription.active.is_(True)))).all()
    for sub in subs:
        if "alert" in (sub.events_json or []):
            s.add(WebhookDelivery(id=uuid7(), subscription_id=sub.id, company_id=company_id, event_type="alert", status="pending",
                                  payload_json={"alert_id": alert.id, "type": alert.type_code, "title": alert.title, "severity": alert.severity,
                                                "created_at": alert.created_at.isoformat() if alert.created_at else None},
                                  next_attempt_at=utcnow()))


async def notify_company(s: AsyncSession, type_code: str, company_id: str, **kw) -> list[Alert]:
    return await emit(s, type_code, company_id, **kw)


async def balance_threshold_hits(s: AsyncSession, acct, bal) -> int:  # noqa: ANN001
    """bal.below / bal.above / bal.drop_pct: evaluate each subscription's own threshold against the new balance."""
    n = 0
    label = acct.nickname or f"••••{acct.account_number_last4}"
    subs = (await s.scalars(select(AlertSubscription).where(
        AlertSubscription.company_id == acct.company_id, AlertSubscription.enabled.is_(True),
        AlertSubscription.alert_type_code.in_(("bal.below", "bal.above", "bal.drop_pct"))))).all()
    for sub in subs:
        p = sub.params_json or {}
        if p.get("account_id") and p["account_id"] != acct.id:
            continue
        hit, title = False, ""
        if sub.alert_type_code == "bal.below" and p.get("threshold") not in (None, ""):
            hit = bal.current_available < Decimal(str(p["threshold"]))
            title = f"{label} available balance {bal.current_available:,.2f} is below {Decimal(str(p['threshold'])):,.2f}"
        elif sub.alert_type_code == "bal.above" and p.get("threshold") not in (None, ""):
            hit = bal.current_available > Decimal(str(p["threshold"]))
            title = f"{label} available balance {bal.current_available:,.2f} is above {Decimal(str(p['threshold'])):,.2f}"
        elif sub.alert_type_code == "bal.drop_pct" and p.get("percent") not in (None, "") and bal.opening_available:
            drop = (bal.opening_available - bal.current_available) / abs(bal.opening_available) * 100 if bal.opening_available else 0
            hit = drop >= Decimal(str(p["percent"]))
            title = f"{label} available balance fell {drop:.0f}% today"
        if hit:
            r = await emit(s, sub.alert_type_code, acct.company_id, user_id=sub.user_id, title=title, link=f"/accounts/{acct.id}",
                           dedupe_key=f"{sub.alert_type_code}:{acct.id}:{sub.user_id}:{clock.today()}")
            n += len(r)
    return n
