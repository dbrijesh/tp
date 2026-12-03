"""AGT-31 Campaign Drafter (SPEC_BANK_ADMIN 5.1, SAM-224). It reads the audience size and the limits, writes copy for each channel inside those limits, checks that disclaimers are present,
and proposes a draft. A person edits and submits; a compliance person approves. It never sends anything."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.deps import Ctx
from app.core.errors import AppError
from app.domain.sam.foundations import staff_scope
from app.engage import service as eg

PLANS = [
    (("passkey", "sign in faster", "passwordless"), {"purpose": "adoption_nudge", "channels": ["banner", "email"], "goal_metric": "passkey_enrolled",
                                                    "rules": {"fact": "authenticator", "op": "eq", "value": "password"}, "name": "Passkey adoption nudge",
                                                    "title": "Sign in faster with a passkey", "body": "{{user.first_name}}, you can sign in to {{company.name}} with your fingerprint or face instead of a password. It takes a minute to set up under your profile."}),
    (("token", "sunset", "hardware"), {"purpose": "migration", "channels": ["banner", "email", "inbox"], "goal_metric": "passkey_enrolled",
                                       "rules": {"fact": "authenticator", "op": "eq", "value": "password"}, "name": "Hardware token migration",
                                       "title": "Move from your hardware token to a passkey", "body": "{{user.first_name}}, hardware tokens are being retired. Set up a passkey now so you can keep signing in to {{company.name}} without a gap."}),
    (("regulatory", "terms", "disclosure", "required notice"), {"purpose": "regulatory_notice", "channels": ["interstitial", "inbox", "email"], "goal_metric": "click",
                                                                "rules": None, "name": "Regulatory notice", "title": "Important notice about your account",
                                                                "body": "{{user.first_name}}, we have updated the terms that apply to {{company.name}}. Please read the notice and confirm that you have seen it."}),
    (("offer", "same-day ach", "same day ach", "wire", "product"), {"purpose": "product_offer", "channels": ["banner", "email", "push"], "goal_metric": "enrollment_requested", "product": "ACHO",
                                                                      "rules": {"not": {"fact": "products", "op": "contains", "value": "ACHO"}}, "name": "ACH origination offer",
                                                                      "title": "Send ACH payments from the portal", "body": "{{user.first_name}}, {{company.name}} can send ACH credits and debits right from the portal."}),
]
DEFAULT = {"purpose": "service_notice", "channels": ["banner", "inbox"], "goal_metric": "click", "rules": None, "name": "Service notice", "title": "A note about your service",
           "body": "{{user.first_name}}, here is an update about your service with us."}


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


def _trim(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[: n - 1].rsplit(" ", 1)[0].rstrip(",.;: ")
    return cut + "."


@agent_tool("campaign_context", "read", "bo.engage.view", "Suggest a purpose, channels and audience for a campaign brief, and say how many people and companies the audience reaches.")
async def campaign_context(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    low = (a.get("brief") or "").lower()
    plan = next((p for keys, p in PLANS if any(k in low for k in keys)), DEFAULT)
    aud = {"rules": plan["rules"]} if plan["rules"] else {}
    pv = await eg.preview(s, aud, staff_scope(ctx))
    cfg = eg.cfg()
    return ToolResult(f"The audience reaches {pv['users']} people at {pv['companies']} companies.", {"plan": {k: v for k, v in plan.items()}, "audience": aud, "preview": pv, "limits": cfg["limits"], "disclaimers": cfg["disclaimers"]},
                      [_c("audience", "preview", "Audience preview", "/backoffice/sam/campaigns")])


def _copy(plan: dict, disclaimer: str) -> dict:
    lim = eg.cfg()["limits"]
    content = {}
    for ch in plan["channels"]:
        body = plan["body"]
        if plan["purpose"] == "product_offer" and ch not in ("sms", "push"):
            body = f"{body} {disclaimer}"
        if ch == "sms":
            body = _trim(body, lim["sms_body"])
        if ch == "push":
            body = _trim(body, lim["push_body"])
        title = plan["title"]
        if ch == "push":
            title = _trim(title, lim["push_title"])
        content[ch] = {"title": title, "body": body}
    return content


@handler("AGT-31")
async def campaign_drafter(rc: RunContext, text: str, context: dict) -> Output:
    if len(text.split()) < 3:
        return Output("Give me a short brief, for example: nudge users without a passkey to set one up.", [], {"tools": [], "answered": False}, [])
    try:
        r = await rc.call("campaign_context", {"brief": text})
    except AppError as e:
        return Output(e.message, [], {"tools": ["campaign_context"], "answered": False}, [])
    d = r.data
    plan = d["plan"]
    content = _copy(plan, d["disclaimers"][0])
    body = {"name": plan["name"], "purpose": plan["purpose"], "channels": plan["channels"], "content": content, "audience": d["audience"], "freq": {"per_day": 1, "total": 3}, "goal_metric": plan["goal_metric"], "goal_product": plan.get("product"),
            "requires_ack": plan["purpose"] == "regulatory_notice"}
    try:
        eg.validate(dict(body))
        checks = "Every message is inside its length limit"
    except AppError as e:  # a draft that fails its own checks is shown with the reason, not proposed
        return Output(f"I could not build a draft that passes the checks: {e.message}", r.citations, {"tools": ["campaign_context"], "answered": False}, [])
    if plan["purpose"] == "product_offer":
        checks += f" and the disclaimer \"{d['disclaimers'][0]}\" is on the banner and email"
    await rc.propose("campaign", f"Draft the campaign: {plan['name']}", {"campaign": body}, 70, [], {"audience_users": d["preview"]["users"]})
    msg = f"{plan['name']} ({plan['purpose'].replace('_', ' ')}) on {', '.join(plan['channels'])}. {r.summary} {checks}. Nothing is sent: a person edits and submits it, and compliance approves it."
    return Output(msg, r.citations, {"tools": ["campaign_context"], "draft": body, "answered": True}, ["Edit the copy before you submit it"])


@kind("campaign", "bo.engage.edit")
async def _accept_campaign(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    c = await eg.create(s, ctx, payload["campaign"])
    p.diff_json = {**p.diff_json, "campaign_id": c.id}
    return "campaign", c.id
