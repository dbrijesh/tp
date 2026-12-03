"""Omnichannel client engagement (SPEC_BANK_ADMIN 5.1). A campaign is made by one person, approved by a compliance person, and delivered by BJ-39.
Rules the engine keeps: caps per campaign and across all marketing, user opt-outs and quiet hours (regulatory notices may override quiet hours, never opt-outs the law requires),
a kill switch for marketing only, and an event on the company timeline for every touch."""
from __future__ import annotations

import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts import service as al
from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.events import port as events
from app.models.alerts2 import AlertPreference
from app.models.comms import Alert
from app.models.engage32 import Campaign, CampaignControl, CampaignDelivery, CampaignEvent, SavedAudience
from app.models.entitlements import Role, UserRole
from app.models.identity import Company, User
from app.models.identity2 import Authenticator
from app.models.onboarding import ClientHealth
from app.models.pricing31 import CompanyPlan
from app.models.sam import ProductEnrollment
from app.policy import core
from app.simulators import notifications

VAR = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")
STATES_EDITABLE = ("draft", "rejected")


@lru_cache(maxsize=1)
def cfg() -> dict:
    return yaml.safe_load((Path(__file__).resolve().parent / "config.yaml").read_text(encoding="utf-8"))


def is_marketing(purpose: str) -> bool:
    return bool(cfg()["purposes"].get(purpose, {}).get("marketing"))


# ---- validation ------------------------------------------------------------------------------------------------
def validate(b: dict) -> dict:
    c = cfg()
    if not (b.get("name") or "").strip():
        raise AppError("VALIDATION_ERROR", "Give the campaign a name.")
    if b.get("purpose") not in c["purposes"]:
        raise AppError("VALIDATION_ERROR", f"Purpose is one of: {', '.join(c['purposes'])}.")
    chans = b.get("channels") or []
    if not chans or any(x not in c["channels"] for x in chans):
        raise AppError("VALIDATION_ERROR", f"Choose at least one channel from: {', '.join(c['channels'])}.")
    content = b.get("content") or {}
    lim = c["limits"]
    for ch in chans:
        t = content.get(ch) or {}
        if not (t.get("body") or "").strip():
            raise AppError("VALIDATION_ERROR", f"The {ch} message needs text.")
        body, title = t["body"], t.get("title") or ""
        caps = {"sms": ("body", lim["sms_body"]), "push": ("body", lim["push_body"]), "banner": ("body", lim["banner_body"]), "interstitial": ("body", lim["interstitial_body"])}
        if ch in caps and len(body) > caps[ch][1]:
            raise AppError("VALIDATION_ERROR", f"The {ch} message is {len(body)} characters. The limit is {caps[ch][1]}.")
        if ch == "push" and len(title) > lim["push_title"]:
            raise AppError("VALIDATION_ERROR", f"The push title is {len(title)} characters. The limit is {lim['push_title']}.")
        if ch == "email" and len(title) > lim["email_subject"]:
            raise AppError("VALIDATION_ERROR", f"The email subject is {len(title)} characters. The limit is {lim['email_subject']}.")
        for v in VAR.findall(f"{title} {body}"):
            if v not in c["variables"]:
                raise AppError("VALIDATION_ERROR", f"{{{{{v}}}}} is not a variable you can use. Use: {', '.join(c['variables'])}.")
    if c["purposes"][b["purpose"]].get("needs_disclaimer"):
        for ch in chans:
            if ch not in ("sms", "push") and not any(d in (content[ch].get("body") or "") for d in c["disclaimers"]):
                raise AppError("VALIDATION_ERROR", f"A product offer needs an approved disclaimer in the {ch} message.")
    if b.get("audience") and b["audience"].get("rules"):
        bad = core._check_cond(b["audience"]["rules"])
        if bad:
            raise AppError("VALIDATION_ERROR", "The audience rules are not valid: " + bad[0])
    fq = b.get("freq") or {}
    if any(int(fq.get(k, 1)) < 1 for k in ("per_day", "total") if k in fq):
        raise AppError("VALIDATION_ERROR", "Frequency caps must be 1 or more.")
    return b


def to_row(b: dict) -> dict:
    return dict(name=b["name"].strip(), purpose=b["purpose"], audience_json=b.get("audience") or {}, channels_json=b["channels"], content_json=b["content"], placement_json=b.get("placement") or [],
                freq_json=b.get("freq") or {"per_day": 1, "total": 3}, priority=int(b.get("priority", 50)), goal_metric=b.get("goal_metric", "click"), goal_product=b.get("goal_product"),
                conversion_days=int(b.get("conversion_days", 14)), requires_ack=bool(b.get("requires_ack") or cfg()["purposes"][b["purpose"]].get("requires_ack")))


# ---- audience --------------------------------------------------------------------------------------------------
async def user_facts(s: AsyncSession, company_scope: list[str] | None = None, user_ids: list[str] | None = None) -> list[dict]:
    """Facts about every active client user, in a handful of queries. Rules are evaluated against these (SAM-219)."""
    q = select(User, Company).join(Company, Company.id == User.company_id).where(User.user_type == "client", User.status == "active", Company.status == "active")
    if company_scope is not None:
        q = q.where(Company.id.in_(company_scope or ["-"]))
    if user_ids is not None:
        q = q.where(User.id.in_(user_ids or ["-"]))
    rows = (await s.execute(q)).all()
    cids = {c.id for _, c in rows}
    prods: dict[str, list[str]] = {}
    for cid, code in (await s.execute(select(ProductEnrollment.company_id, ProductEnrollment.product_code).where(ProductEnrollment.status == "active", ProductEnrollment.company_id.in_(cids or ["-"])))).all():
        prods.setdefault(cid, []).append(code)
    plans = {p.company_id: p.plan_key for p in (await s.scalars(select(CompanyPlan).where(CompanyPlan.company_id.in_(cids or ["-"])))).all()}
    health = {}
    for h in (await s.scalars(select(ClientHealth).where(ClientHealth.company_id.in_(cids or ["-"])).order_by(ClientHealth.as_of))).all():
        health[h.company_id] = h.overall
    uids = [u.id for u, _ in rows]
    roles: dict[str, list[str]] = {}
    for uid, name in (await s.execute(select(UserRole.user_id, Role.name).join(Role, Role.id == UserRole.role_id).where(UserRole.user_id.in_(uids or ["-"])))).all():
        roles.setdefault(uid, []).append(name.lower())
    passkeys = set((await s.scalars(select(Authenticator.user_id).where(Authenticator.kind == "passkey", Authenticator.revoked_at.is_(None), Authenticator.user_id.in_(uids or ["-"])))).all())
    now = utcnow()
    out = []
    for u, c in rows:
        h = health.get(c.id)
        out.append({"user_id": u.id, "company_id": c.id, "company_name": c.name, "first_name": (u.display_name or "").split(" ")[0], "segment": c.segment, "cos": c.cos_code, "plan": plans.get(c.id, "growth"),
                    "products": sorted(prods.get(c.id, [])), "health_band": None if h is None else ("high" if h >= 70 else "medium" if h >= 40 else "low"), "currency": c.base_currency,
                    "roles": roles.get(u.id, []), "last_login_days": 9999 if not u.last_login_at else (now - u.last_login_at).days, "authenticator": "passkey" if u.id in passkeys else "password"})
    return out


def match(rules: dict | None, f: dict) -> bool:
    return core.matches(rules, f) if rules else True


async def preview(s: AsyncSession, audience: dict, company_scope: list[str] | None) -> dict:
    """SAM-219: counts and a sample before anyone submits."""
    rules = (audience or {}).get("rules")
    if audience and audience.get("saved_id"):
        sa = await s.get(SavedAudience, audience["saved_id"])
        rules = sa.rules_json.get("rules") if sa else rules
    if rules:
        bad = core._check_cond(rules)
        if bad:
            raise AppError("VALIDATION_ERROR", "The audience rules are not valid: " + bad[0])
    hit = [f for f in await user_facts(s, company_scope) if match(rules, f)]
    return {"users": len(hit), "companies": len({f["company_id"] for f in hit}), "sample": [{"user_id": f["user_id"], "company": f["company_name"], "segment": f["segment"], "products": f["products"]} for f in hit[:10]]}


async def audience_rules(s: AsyncSession, c: Campaign) -> dict | None:
    a = c.audience_json or {}
    if a.get("saved_id"):
        sa = await s.get(SavedAudience, a["saved_id"])
        if sa:
            return sa.rules_json.get("rules")
    return a.get("rules")


# ---- lifecycle -------------------------------------------------------------------------------------------------
async def create(s: AsyncSession, ctx, b: dict) -> Campaign:
    c = Campaign(id=uuid7(), owner_id=ctx.user_id, status="draft", **to_row(validate(b)))
    if b.get("start_at"):
        c.start_at = _dt(b["start_at"])
    if b.get("end_at"):
        c.end_at = _dt(b["end_at"])
    s.add(c)
    await audit(s, ctx, "campaign.created", "campaign", c.id, after={"name": c.name, "purpose": c.purpose, "channels": c.channels_json}, reason="Campaign drafted")
    return c


def _dt(v):
    from datetime import datetime, timezone

    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise AppError("VALIDATION_ERROR", "Use a date and time like 2026-12-10T09:00:00.") from None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def update(s: AsyncSession, ctx, c: Campaign, b: dict) -> Campaign:
    """A change after approval sends the campaign back for review (SAM-225)."""
    if c.status in ("active", "expired"):
        raise AppError("INVALID_STATE", "An active campaign cannot be edited. Pause it first.")
    was = c.status
    for k, v in to_row(validate(b)).items():
        setattr(c, k, v)
    if b.get("start_at"):
        c.start_at = _dt(b["start_at"])
    if "end_at" in b:
        c.end_at = _dt(b["end_at"]) if b["end_at"] else None
    c.revision += 1
    if was in ("in_review", "approved", "paused", "rejected"):
        c.status, c.decided_by, c.decision_note = "draft", None, None
    await audit(s, ctx, "campaign.edited", "campaign", c.id, after={"revision": c.revision, "sent_back": was != "draft"}, reason="Campaign edited")
    return c


async def submit(s: AsyncSession, ctx, c: Campaign) -> Campaign:
    if c.status not in STATES_EDITABLE:
        raise AppError("INVALID_STATE", f"Only a draft can be sent for review. This one is {c.status.replace('_', ' ')}.")
    c.status, c.submitted_by = "in_review", ctx.user_id
    await audit(s, ctx, "campaign.submitted", "campaign", c.id, reason="Sent for compliance review")
    return c


async def decide(s: AsyncSession, ctx, c: Campaign, approve: bool, note: str | None) -> Campaign:
    if c.status != "in_review":
        raise AppError("INVALID_STATE", "Only a campaign in review can be decided.")
    if c.submitted_by == ctx.user_id:
        raise AppError("FORBIDDEN", "A different person has to approve this campaign. You sent it for review.")
    if not approve and not (note or "").strip():
        raise AppError("VALIDATION_ERROR", "Say what needs to change.")
    c.status, c.decided_by, c.decision_note = ("approved" if approve else "rejected"), ctx.user_id, note
    await audit(s, ctx, "campaign.approved" if approve else "campaign.rejected", "campaign", c.id, reason=note or "Approved by compliance")
    return c


async def set_state(s: AsyncSession, ctx, c: Campaign, action: str) -> Campaign:
    if action == "pause" and c.status == "active":
        c.status = "paused"
    elif action == "resume" and c.status == "paused":
        c.status = "active"
    else:
        raise AppError("INVALID_STATE", f"A {c.status} campaign cannot be {action}d.")
    await audit(s, ctx, f"campaign.{action}d", "campaign", c.id, reason=f"Campaign {action}d")
    return c


async def marketing_paused(s: AsyncSession) -> bool:
    r = await s.get(CampaignControl, "marketing_paused")
    return bool(r and r.value == "yes")


async def kill_marketing(s: AsyncSession, ctx, on: bool, reason: str) -> dict:
    if not reason.strip():
        raise AppError("VALIDATION_ERROR", "Say why you are pausing marketing.")
    r = await s.get(CampaignControl, "marketing_paused")
    if r is None:
        r = CampaignControl(name="marketing_paused")
        s.add(r)
    r.value, r.set_by, r.set_at = ("yes" if on else "no"), ctx.user_id, utcnow()
    await audit(s, ctx, "campaign.marketing_paused" if on else "campaign.marketing_resumed", "campaign_control", "marketing_paused", reason=reason)
    return {"paused": on}


# ---- eligibility and delivery ----------------------------------------------------------------------------------
async def _touch_counts(s: AsyncSession, campaign_id: str, user_id: str, now) -> tuple[int, int]:
    day = now - timedelta(days=1)
    tot = await s.scalar(select(func.count(func.distinct(CampaignDelivery.channel))).where(CampaignDelivery.campaign_id == campaign_id, CampaignDelivery.user_id == user_id, CampaignDelivery.status == "sent"))
    today = await s.scalar(select(func.count()).select_from(CampaignDelivery).where(CampaignDelivery.campaign_id == campaign_id, CampaignDelivery.user_id == user_id, CampaignDelivery.status == "sent", CampaignDelivery.created_at >= day))
    return int(tot or 0), int(today or 0)


async def blocked(s: AsyncSession, c: Campaign, f: dict, now, channel: str | None = None) -> str | None:
    """Why this user must not get this campaign now, or None. Order: kill switch, opt-out, caps, quiet hours."""
    p = cfg()["purposes"][c.purpose]
    if p.get("marketing"):
        if await marketing_paused(s):
            return "Marketing is paused"
        pref = await s.scalar(select(AlertPreference).where(AlertPreference.user_id == f["user_id"], AlertPreference.alert_key == "marketing"))
        if pref is not None and not pref.enabled:
            return "The user opted out of marketing"
        week = await s.scalar(select(func.count()).select_from(CampaignDelivery).where(CampaignDelivery.user_id == f["user_id"], CampaignDelivery.status == "sent", CampaignDelivery.purpose.in_([k for k, v in cfg()["purposes"].items() if v.get("marketing")]),
                                                                                       CampaignDelivery.created_at >= now - timedelta(days=7)))
        if int(week or 0) >= int(cfg()["global_marketing_per_week"]):
            return "The user has had the most marketing touches allowed this week"
    fq = c.freq_json or {}
    tot, today = await _touch_counts(s, c.id, f["user_id"], now)
    if fq.get("total") and tot >= int(fq["total"]):
        return "The campaign cap for this user is reached"
    if fq.get("per_day") and today >= int(fq["per_day"]):
        return "The daily cap for this user is reached"
    if not p.get("overrides_quiet_hours"):
        d = await s.scalar(select(AlertPreference).where(AlertPreference.user_id == f["user_id"], AlertPreference.alert_key == "*"))
        if d and d.quiet_start and al.quiet_until(now, d.quiet_start, d.quiet_end, d.tz):
            return "Quiet hours"
    return None


def render(text: str, f: dict, product: str = "") -> str:
    vals = {"company.name": f["company_name"], "user.first_name": f["first_name"], "product.name": product}
    return VAR.sub(lambda m: vals.get(m.group(1), ""), text)


async def _record(s: AsyncSession, c: Campaign, f: dict, channel: str, status: str = "sent", note: str | None = None) -> None:
    s.add(CampaignDelivery(id=uuid7(), campaign_id=c.id, user_id=f["user_id"], company_id=f["company_id"], channel=channel, purpose=c.purpose, status=status, note=note))
    await events.publish(s, f"campaign.{'delivered' if status == 'sent' else 'skipped'}", actor_type="system", actor_id=None, company_id=f["company_id"], subject_type="campaign", subject_id=c.id,
                         payload={"channel": channel, "purpose": c.purpose, "user_id": f["user_id"], "note": note})


async def deliver_push_channels(s: AsyncSession, c: Campaign, f: dict, now) -> int:
    n = 0
    u = await s.get(User, f["user_id"])
    for ch in c.channels_json:
        if ch in ("banner", "interstitial"):
            continue  # shown when the user opens a screen
        t = c.content_json.get(ch) or {}
        title, body = render(t.get("title") or c.name, f), render(t["body"], f)
        done = await s.scalar(select(func.count()).select_from(CampaignDelivery).where(CampaignDelivery.campaign_id == c.id, CampaignDelivery.user_id == u.id, CampaignDelivery.channel == ch, CampaignDelivery.status == "sent"))
        if done:
            continue
        if ch == "inbox":
            s.add(Alert(id=uuid7(), user_id=u.id, company_id=u.company_id, type_code="campaign", severity="info", title=title[:200], body=body, link=None, dedupe_key=f"camp:{c.id}:{u.id}"))
        else:
            dest = await al._contact(s, u, "email" if ch == "email" else ch)
            if not dest:
                await _record(s, c, f, ch, "skipped", "No verified contact point")
                continue
            await notifications.send(s, ch, dest, f"{title}\n\n{body}" if ch == "email" else (body if ch == "sms" else f"{title}: {body}"), subject=f"[Demo Bank] {title}" if ch == "email" else None, user_id=u.id, company_id=u.company_id)
        await _record(s, c, f, ch)
        n += 1
    return n


async def run(s: AsyncSession, now=None) -> dict:
    """BJ-39: activate approved campaigns whose time has come, expire finished ones, and send push, email, SMS and inbox messages in batches. Banners and interstitials are shown by the portal."""
    now = now or utcnow()
    started = expired = sent = skipped = 0
    for c in (await s.scalars(select(Campaign).where(Campaign.status.in_(("approved", "active", "paused"))))).all():
        if c.status == "approved" and c.start_at <= now and (c.end_at is None or c.end_at > now):
            c.status, c.activated_at, started = "active", now, started + 1
            await audit(s, None, "campaign.activated", "campaign", c.id, reason="Start time reached", actor_type="system")
        if c.status in ("active", "paused") and c.end_at is not None and c.end_at <= now:
            c.status, expired = "expired", expired + 1
            continue
        if c.status != "active":
            continue
        rules = await audience_rules(s, c)
        batch = 0
        for f in await user_facts(s):
            if not match(rules, f):
                continue
            if batch >= cfg()["batch_size"]:
                break
            why = await blocked(s, c, f, now)
            if why:
                skipped += 1
                continue
            n = await deliver_push_channels(s, c, f, now)
            sent += n
            batch += 1 if n else 0
    conv = await measure_conversions(s, now)
    return {"started": started, "expired": expired, "sent": sent, "skipped": skipped, "conversions": conv}


async def measure_conversions(s: AsyncSession, now) -> int:
    """SAM-227: a conversion is the goal reached inside the window after the first touch. Written once per user."""
    n = 0
    for c in (await s.scalars(select(Campaign).where(Campaign.status.in_(("active", "paused", "expired")), Campaign.goal_metric.in_(("passkey_enrolled", "enrollment_requested"))))).all():
        first = dict((await s.execute(select(CampaignDelivery.user_id, func.min(CampaignDelivery.created_at)).where(CampaignDelivery.campaign_id == c.id, CampaignDelivery.status == "sent").group_by(CampaignDelivery.user_id))).all())
        seen = set((await s.scalars(select(CampaignEvent.user_id).where(CampaignEvent.campaign_id == c.id, CampaignEvent.kind == "conversion"))).all())
        for uid, at in first.items():
            if uid in seen:
                continue
            end = at + timedelta(days=c.conversion_days)
            u = await s.get(User, uid)
            if c.goal_metric == "passkey_enrolled":
                hit = await s.scalar(select(func.count()).select_from(Authenticator).where(Authenticator.user_id == uid, Authenticator.kind == "passkey", Authenticator.created_at >= at, Authenticator.created_at <= end))
            else:
                hit = await s.scalar(select(func.count()).select_from(ProductEnrollment).where(ProductEnrollment.company_id == u.company_id, ProductEnrollment.product_code == (c.goal_product or ""), ProductEnrollment.created_at >= at, ProductEnrollment.created_at <= end))
            if hit:
                co = await s.get(Company, u.company_id)
                s.add(CampaignEvent(id=uuid7(), campaign_id=c.id, user_id=uid, company_id=u.company_id, kind="conversion", channel=None, segment=co.segment if co else None))
                n += 1
    return n


# ---- the portal side -------------------------------------------------------------------------------------------
async def active_for(s: AsyncSession, user: User, screen: str | None, now=None) -> list[dict]:
    """Banners and interstitials this user should see on this screen right now. Highest priority first; an interstitial that needs an acknowledgement comes first."""
    now = now or utcnow()
    fl = await user_facts(s, user_ids=[user.id])
    if not fl:
        return []
    f = fl[0]
    out = []
    for c in (await s.scalars(select(Campaign).where(Campaign.status == "active", Campaign.start_at <= now).order_by(Campaign.priority.desc()))).all():
        if c.end_at and c.end_at <= now:
            continue
        chans = [ch for ch in c.channels_json if ch in ("banner", "interstitial")]
        if not chans or (c.placement_json and screen not in c.placement_json):
            continue
        if not match(await audience_rules(s, c), f):
            continue
        done = set((await s.scalars(select(CampaignEvent.kind).where(CampaignEvent.campaign_id == c.id, CampaignEvent.user_id == user.id, CampaignEvent.kind.in_(("dismiss", "ack"))))).all())
        if done:
            continue
        if is_marketing(c.purpose):
            if await marketing_paused(s):
                continue
            pref = await s.scalar(select(AlertPreference).where(AlertPreference.user_id == user.id, AlertPreference.alert_key == "marketing"))
            if pref is not None and not pref.enabled:
                continue
        for ch in chans:
            t = c.content_json.get(ch) or {}
            out.append({"id": c.id, "channel": ch, "purpose": c.purpose, "title": render(t.get("title") or c.name, f), "body": render(t["body"], f), "requires_ack": c.requires_ack and ch == "interstitial", "priority": c.priority})
    out.sort(key=lambda x: (not x["requires_ack"], x["channel"] != "interstitial", -x["priority"]))
    return out


async def record_event(s: AsyncSession, user: User, campaign_id: str, kind: str, channel: str | None, screen: str | None) -> None:
    if kind not in ("impression", "click", "dismiss", "ack"):
        raise AppError("VALIDATION_ERROR", "An event is impression, click, dismiss or ack.")
    c = await s.get(Campaign, campaign_id)
    if c is None or c.status not in ("active", "paused", "expired"):
        raise AppError("NOT_FOUND", "That campaign is not running.")
    if kind == "dismiss" and c.requires_ack and channel == "interstitial":
        raise AppError("VALIDATION_ERROR", "This notice has to be acknowledged. Choose Acknowledge to continue.")
    co = await s.get(Company, user.company_id)
    if kind == "impression":
        have = await s.scalar(select(func.count()).select_from(CampaignEvent).where(CampaignEvent.campaign_id == c.id, CampaignEvent.user_id == user.id, CampaignEvent.kind == "impression", CampaignEvent.screen_id == screen))
        if have:
            return
    s.add(CampaignEvent(id=uuid7(), campaign_id=c.id, user_id=user.id, company_id=user.company_id, kind=kind, channel=channel, screen_id=screen, segment=co.segment if co else None))
    if kind == "impression":
        s.add(CampaignDelivery(id=uuid7(), campaign_id=c.id, user_id=user.id, company_id=user.company_id, channel=channel or "banner", purpose=c.purpose, status="sent"))
    await events.publish(s, f"campaign.{kind}", actor_type="client_user", actor_id=user.id, company_id=user.company_id, subject_type="campaign", subject_id=c.id, payload={"channel": channel, "screen": screen})


async def performance(s: AsyncSession, campaign_id: str) -> dict:
    c = await s.get(Campaign, campaign_id)
    if c is None:
        raise AppError("NOT_FOUND", "That campaign does not exist.")
    dl = (await s.execute(select(CampaignDelivery.channel, func.count()).where(CampaignDelivery.campaign_id == c.id, CampaignDelivery.status == "sent").group_by(CampaignDelivery.channel))).all()
    ev = (await s.execute(select(CampaignEvent.kind, CampaignEvent.channel, func.count()).where(CampaignEvent.campaign_id == c.id).group_by(CampaignEvent.kind, CampaignEvent.channel))).all()
    kinds: dict[str, int] = {}
    for k, _ch, n in ev:
        kinds[k] = kinds.get(k, 0) + n
    delivered = sum(n for _, n in dl)
    return {"campaign_id": c.id, "name": c.name, "status": c.status, "delivered": {ch: n for ch, n in dl}, "delivered_total": delivered, "impressions": kinds.get("impression", 0), "clicks": kinds.get("click", 0),
            "dismissals": kinds.get("dismiss", 0), "acknowledgements": kinds.get("ack", 0), "conversions": kinds.get("conversion", 0),
            "click_rate": f"{(kinds.get('click', 0) / max(kinds.get('impression', 0), 1) * 100):.1f}"}
