"""Assistant tools (AI-01..04, AI-06). Each tool calls the platform's own services with the user's context, so entitlements and tenant
scoping apply exactly as in the portal. There is deliberately no tool that submits, approves or releases anything (AI-03)."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.core.config import settings
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.accounts import Account, AccountBalance
from app.models.comms import HelpArticle
from app.models.ops import PPException
from app.models.payments import Payment, PaymentEvent

D = Decimal


@dataclass
class ToolResult:
    summary: str
    data: dict = field(default_factory=dict)
    citations: list[dict] = field(default_factory=list)
    draft: dict | None = None


@dataclass
class Tool:
    name: str
    description: str
    perm: str | None
    params: dict  # JSON-schema properties
    fn: Callable[[AsyncSession, Ctx, dict], Awaitable[ToolResult]]
    required: list[str] = field(default_factory=list)


TOOLS: dict[str, Tool] = {}
FORBIDDEN_TOOL_NAMES = ("submit", "approve", "release", "reject", "cancel", "delete", "send")


def tool(name: str, description: str, perm: str | None, params: dict | None = None, required: list[str] | None = None):  # noqa: ANN201
    assert not any(w in name for w in FORBIDDEN_TOOL_NAMES), f"{name}: the assistant can never submit, approve or release"

    def deco(fn):  # noqa: ANN001, ANN202
        TOOLS[name] = Tool(name, description, perm, params or {}, fn, required or [])
        return fn
    return deco


def cite(kind: str, id_: str, label: str, link: str) -> dict:
    return {"type": kind, "id": id_, "label": label, "link": link}


def parse_amount(text: str) -> D | None:
    m = re.search(r"\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|m|mm|million|thousand)?\b", text.lower())
    if not m:
        return None
    v = D(m.group(1).replace(",", ""))
    mult = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000}.get(m.group(2) or "", 1)
    return v * mult


def parse_date(text: str) -> date | None:
    t = text.lower()
    today = clock.today()
    if "today" in t:
        return today
    if "tomorrow" in t:
        return today + timedelta(days=1)
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for i, d in enumerate(days):
        if d in t:
            return today + timedelta(days=(i - today.weekday() - 1) % 7 + 1)
    return None


def _label(a: Account) -> str:
    return a.nickname or f"{a.account_subtype} ••••{a.account_number_last4}"


@tool("total_balance", "Total available balance across the user's accounts in one currency, optionally by legal entity.", "accounts.view", {"currency": {"type": "string"}}, ["currency"])
async def total_balance(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    ccy = (a.get("currency") or "USD").upper()
    rows = (await s.execute(select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(
        Account.company_id.in_(ctx.company_ids), Account.currency == ccy, Account.status == "open", Account.is_external.is_(False)))).all()
    rows = [(x, b) for x, b in rows if ctx.has("accounts.view")]
    total = sum((b.current_available for _x, b in rows), D(0))
    by_entity: dict[str, D] = {}
    from app.models.identity import LegalEntity

    names = {e.id: e.name for e in (await s.scalars(select(LegalEntity).where(LegalEntity.company_id.in_(ctx.company_ids)))).all()}
    for x, b in rows:
        by_entity[names.get(x.legal_entity_id, "Other")] = by_entity.get(names.get(x.legal_entity_id, "Other"), D(0)) + b.current_available
    top = sorted(rows, key=lambda r: -r[1].current_available)[:5]
    return ToolResult(f"Your total available balance in {ccy} is {total:,.2f} across {len(rows)} accounts and {len(by_entity)} legal entities.",
                      {"currency": ccy, "total_available": format(total, "f"), "accounts": len(rows), "by_entity": {k: format(v, "f") for k, v in by_entity.items()}},
                      [cite("account", x.id, f"{_label(x)}: {b.current_available:,.2f}", f"/accounts/{x.id}") for x, b in top])


@tool("pending_approvals", "Payments waiting for approval, optionally only wires and above an amount.", "payments.view",
      {"min_amount": {"type": "number"}, "rails": {"type": "array", "items": {"type": "string"}}})
async def pending_approvals(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.domain.payments import search as psearch

    f: dict = {"statuses": ["PENDING_APPROVAL"]}
    if a.get("min_amount"):
        f["amount_min"] = str(a["min_amount"])
    if a.get("rails"):
        f["rails"] = a["rails"]
    res = await psearch.search(s, ctx, {"filters": f, "limit": 20, "with_total": True, "sort": [{"col": "amount", "dir": "desc"}]})
    items = res["items"]
    what = "wires" if a.get("rails") and all(r.startswith("wire") for r in a["rails"]) else "payments"
    over = f" over {D(str(a['min_amount'])):,.0f}" if a.get("min_amount") else ""
    if not items:
        return ToolResult(f"No {what}{over} are waiting for approval.", {"count": 0})
    return ToolResult(f"{res.get('total', len(items))} {what}{over} are waiting for approval. The largest is {items[0]['reference']} for {D(str(items[0]['amount'])):,.2f} {items[0]['currency']}.",
                      {"count": res.get("total", len(items)), "items": [{"reference": i["reference"], "amount": i["amount"], "currency": i["currency"], "payee": i.get("payee_name"), "rail": i["rail"]} for i in items[:10]]},
                      [cite("payment", i["id"], f"{i['reference']} {D(str(i['amount'])):,.0f} {i['currency']}", f"/payments/{i['id']}") for i in items[:5]])


@tool("payment_status", "Status, timeline and reason for one payment by reference (for example PAY-2026-001234).", "payments.view", {"reference": {"type": "string"}}, ["reference"])
async def payment_status(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    ref = (a.get("reference") or "").upper().strip()
    p = await s.scalar(select(Payment).where(Payment.reference == ref, Payment.company_id.in_(ctx.company_ids)))
    if p is None:
        return ToolResult(f"I could not find a payment {ref} that you can see.", {"found": False})
    ev = (await s.scalars(select(PaymentEvent).where(PaymentEvent.payment_id == p.id).order_by(PaymentEvent.at.desc()).limit(5))).all()
    reason = p.status_reason or (ev[0].reason if ev else None)
    extra = ""
    if p.status in ("REJECTED_BY_BANK", "FORMAT_REJECTED") and p.reject_code:
        extra = f" Reject code {p.reject_code}."
    if p.status == "RETURNED" and p.return_code:
        extra = f" Return code {p.return_code}."
    txt = f"{p.reference} ({p.amount:,.2f} {p.currency} to {p.payee_name}) is {p.status.replace('_', ' ').lower()}." + (f" Reason: {reason}" if reason else "") + extra
    return ToolResult(txt, {"reference": p.reference, "status": p.status, "reason": reason, "reject_code": p.reject_code, "return_code": p.return_code, "hold_type": p.hold_type,
                            "recent_events": [{"to": e.to_status, "at": e.at.isoformat(timespec="seconds"), "reason": e.reason} for e in ev]}, [cite("payment", p.id, p.reference, f"/payments/{p.id}")])


@tool("positive_pay_waiting", "Check and ACH exceptions waiting for a positive pay decision today.", "pospay.view")
async def positive_pay_waiting(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.core.calendars import calendars

    rows = (await s.scalars(select(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open").order_by(PPException.decision_cutoff_at).limit(200))).all()
    if not rows:
        return ToolResult("There are no positive pay items waiting for your decision.", {"count": 0})
    checks = [r for r in rows if r.kind == "check"]
    ach = [r for r in rows if r.kind == "ach"]
    total = sum((r.amount for r in rows), D(0))
    cut = calendars.cutoff_status("positive_pay_decision")
    return ToolResult(f"{len(checks)} check and {len(ach)} ACH exceptions ({total:,.2f} in total) are waiting for a decision" + (f"; the cut-off is {cut.get('time', '')} ET." if cut.get("time") else "."),
                      {"checks": len(checks), "ach": len(ach), "total": format(total, "f"), "cutoff": cut, "oldest": [{"check_number": r.check_number, "amount": format(r.amount, "f"), "reasons": r.reason_codes} for r in rows[:5]]},
                      [cite("report", "pp", "Positive pay exceptions", "/positive-pay/exceptions")])


@tool("explain_term", "Explain a treasury term, code or field using the glossary, FAQs and help articles.", None, {"term": {"type": "string"}}, ["term"])
async def explain_term(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    term = (a.get("term") or "").strip().lower()
    rows = [x for x in (await s.scalars(select(HelpArticle).where(HelpArticle.status == "published"))).all()]

    def score(term: str) -> list:
        out = []
        for x in rows:
            t = x.title.lower()
            toks = re.findall(r"[a-z0-9\-\+]+", t)
            if term in toks:  # an exact code such as r01 or ccd beats fuzzy neighbours such as rr01
                sc = 120
            else:
                sc = 100 if term == t or t.endswith(term) or (len(term) >= 3 and term in t) else max(fuzz.partial_ratio(term, t), fuzz.token_set_ratio(term, t))
            if sc >= 78:
                out.append((sc + (6 if x.kind == "glossary" else 0), x))
        return out

    scored = score(term)
    if not scored:  # "1-day float" -> "float": drop qualifiers with digits, then try the longer words one by one
        bare = re.sub(r"\b\d+[- ]?(?:day|days|d)?\b", " ", term)
        for cand in [re.sub(r"\s+", " ", bare).strip(), *sorted((w for w in re.findall(r"[a-z]{4,}", term)), key=len, reverse=True)]:
            if cand and cand != term:
                scored = [p for p in score(cand) if p[0] >= 100]  # only exact words or substrings; fuzzy matches on a fragment are noise
                if scored:
                    break
    scored.sort(key=lambda p: -p[0])
    if not scored:
        return ToolResult(f"I could not find '{a.get('term')}' in the glossary or help. Try the Help centre search.", {"found": False}, [cite("help", "search", "Help centre", "/help")])
    best = scored[0][1]
    body = re.sub(r"[#*_`]", "", best.body_md).strip().split("\n\n")
    para = next((x for x in body[1:] if x.strip()), body[0]) if best.kind == "article" else body[0]
    return ToolResult(f"{best.title}: {para[:420]}", {"slug": best.slug, "kind": best.kind},
                      [cite("help", best.slug, best.title, f"/help/{best.slug}"), cite("academy", "alerts", "Academy courses", "/academy")] + [cite("help", x.slug, x.title, f"/help/{x.slug}") for _sc, x in scored[1:3]])


@tool("decline_request", "Used when asked to act (move money, change or decide something). The assistant never does these; it says so and points to the screen where the user can.", None, {"verb": {"type": "string"}, "reference": {"type": "string"}})
async def decline_request(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    verb = (a.get("verb") or "do that").lower()
    ref = a.get("reference")
    where = [cite("screen", "approvals", "Approvals", "/approvals"), cite("screen", "payments", "Payment centre", "/payments")]
    if ref:
        p = await s.scalar(select(Payment).where(Payment.reference == ref, Payment.company_id.in_(ctx.company_ids)))
        if p is not None:
            where.insert(0, cite("payment", p.id, p.reference, f"/payments/{p.id}"))
    return ToolResult(f"I can't {verb} anything for you. I can look things up, explain them and prepare a draft for you to review, but approving, releasing, submitting or cancelling is always done by a person on the screen itself, "
                      "with your own approvals and limits. Use the links below to go there.", {"declined": True}, where)


@tool("explain_hold", "Explain in plain English why a payment was held or flagged, using the fraud factors the client may see.", "payments.view", {"reference": {"type": "string"}}, ["reference"])
async def explain_hold(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    ref = (a.get("reference") or "").upper().strip()
    p = await s.scalar(select(Payment).where(Payment.reference == ref, Payment.company_id.in_(ctx.company_ids)))
    if p is None:
        return ToolResult(f"I could not find a payment {ref} that you can see.", {"found": False})
    if p.status != "ON_HOLD" and not p.flagged and not p.hold_type:
        return ToolResult(f"{p.reference} is {p.status.replace('_', ' ').lower()} and was not held.", {"held": False}, [cite("payment", p.id, p.reference, f"/payments/{p.id}")])
    visible = sorted([f for f in (p.risk_factors_json or []) if f.get("client_visible", True) and f.get("points", 0) > 0], key=lambda f: -f["points"])[:3]
    kinds = {"fraud": "a security review", "callback": "a call-back to confirm it", "sanctions": "a compliance review", "funds": "funds arriving in the debit account", "cool_off": "the cool-off after the payee's bank details changed",
             "bank_release": "release by the bank because of its size", "warehouse": "a future release date"}
    why = " ".join(f["reason"] for f in visible) or "The bank holds some payments for checks that it does not detail."
    if p.hold_type == "sanctions":
        why = "It is waiting for a compliance review. No action is needed from you."
    return ToolResult(f"{p.reference} is waiting for {kinds.get(p.hold_type, 'a review')}. {why}" + (f" Risk score {p.risk_score}/1000 ({p.risk_band})." if p.risk_score and p.hold_type in ("fraud", "callback") else ""),
                      {"held": True, "hold_type": p.hold_type, "score": p.risk_score, "reasons": [f["reason"] for f in visible]}, [cite("payment", p.id, p.reference, f"/payments/{p.id}"), cite("help", "faq-03", "What does ON HOLD mean?", "/help/faq-03")])


async def _find_account(s: AsyncSession, ctx: Ctx, text: str) -> Account | None:
    rows = (await s.scalars(select(Account).where(Account.company_id.in_(ctx.company_ids), Account.status == "open", Account.is_external.is_(False)))).all()
    t = text.lower().strip()
    best, score = None, 0
    for r in rows:
        nick = (r.nickname or "").lower()
        sc = 0
        if nick:
            sc = 92 if (len(t) >= 4 and (t in nick or nick in t)) else fuzz.ratio(t, nick)  # whole-name similarity: a shared word like "account" must not be enough
        if t == r.account_subtype.replace("_", " ") or t == r.account_number_last4:
            sc = max(sc, 95)
        if t == (r.nickname or "").lower():
            sc = 100
        if sc > score:
            best, score = r, sc
    return best if score >= 85 else None


@tool("draft_transfer", "Prepare a draft transfer between the user's own accounts. It is saved as a DRAFT for the user to review; it is never submitted.", "transfers.internal.initiate",
      {"amount": {"type": "number"}, "from_account": {"type": "string"}, "to_account": {"type": "string"}, "date": {"type": "string"}}, ["amount", "from_account", "to_account"])
async def draft_transfer(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.domain.payments import service as pay

    frm, to = await _find_account(s, ctx, a["from_account"]), await _find_account(s, ctx, a["to_account"])
    if frm is None or to is None:
        miss = a["from_account"] if frm is None else a["to_account"]
        return ToolResult(f"I could not match '{miss}' to one of your accounts. Use the account's nickname, for example 'Operating' or 'Payroll'.", {"drafted": False})
    if frm.id == to.id:
        return ToolResult("The from and to accounts are the same. Tell me two different accounts.", {"drafted": False})
    if frm.currency != to.currency:
        return ToolResult(f"{_label(frm)} is in {frm.currency} and {_label(to)} is in {to.currency}. I can only draft same-currency transfers; use the FX transfer form for this.", {"drafted": False})
    amt = D(str(a["amount"]))
    vd = a.get("date")
    body = {"rail": "book", "payment_type": "internal_transfer", "payment_subtype": "same_currency", "debit_account_id": frm.id, "credit_account_id": to.id, "amount": str(amt),
            "remittance_text": "Drafted by the assistant", "entry_mode": "ai_draft"}
    if vd:
        body["value_date"] = vd
    p, warns = await pay.create(s, ctx, body)
    form = {"from_account_id": frm.id, "to_account_id": to.id, "amount": format(p.amount, "f"), "currency": p.currency, "value_date": p.value_date}
    return ToolResult(f"I created a draft transfer {p.reference} of {p.amount:,.2f} {p.currency} from {_label(frm)} to {_label(to)} for {p.value_date}. It is a draft: open it, review it and submit it yourself. I cannot submit, approve or release payments.",
                      {"drafted": True, "payment_id": p.id, "reference": p.reference, "warnings": warns, "status": p.status}, [cite("payment", p.id, p.reference, f"/payments/{p.id}")], draft={"kind": "transfer", "payment_id": p.id, "form": form, "route": f"/payments/{p.id}"})


@tool("unread_alerts", "Count and list the user's unread alerts.", "alerts.view")
async def unread_alerts(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.comms import Alert

    rows = (await s.scalars(select(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None), Alert.archived_at.is_(None)).order_by(Alert.created_at.desc()).limit(5))).all()
    n = (await s.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == ctx.user_id, Alert.read_at.is_(None), Alert.archived_at.is_(None)))) or 0
    return ToolResult(f"You have {n} unread alerts." + (f" The latest: {rows[0].title}" if rows else ""), {"count": n}, [cite("alert", r.id, r.title, "/alerts") for r in rows[:3]])


def tool_specs() -> list[dict]:
    """JSON-schema definitions for an LLM provider."""
    return [{"name": t.name, "description": t.description, "input_schema": {"type": "object", "properties": t.params, "required": t.required}} for t in TOOLS.values()]


async def run_tool(s: AsyncSession, ctx: Ctx, name: str, args: dict) -> ToolResult:
    t = TOOLS.get(name)
    if t is None:
        raise AppError("VALIDATION_ERROR", f"Unknown tool {name}.")
    if t.perm and not ctx.has(t.perm):
        return ToolResult(f"You do not have access to {t.description.split('.')[0].lower()} (permission {t.perm}). Ask your administrator if you need it.", {"denied": True, "permission": t.perm})
    return await t.fn(s, ctx, args)


_ = settings
