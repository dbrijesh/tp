"""Support desk (SPEC_BANK_ADMIN 4.3): the live entitlement explorer, point-in-time rights, signed access reviews, the "why can't..." trace, the unified work queue and knowledge gaps.
All reads take the staff scope (`staff_scope(ctx)`), so a staff member only ever sees the companies their attributes allow."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import re
from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.config import settings
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.entitlements import admin as eadm
from app.entitlements import service as ents
from app.entitlements.catalog import PERM_SERVICE
from app.models.bank_admin import BizEvent
from app.models.entitlements import LimitDef, Role, UserRole
from app.models.ent2 import Grant
from app.models.identity import Company, User, UserSession
from app.models.identity2 import AuthDecision
from app.models.ops import ApprovalRule
from app.models.session_intel import SessionAction
from app.models.support import AccessReviewExport, SupportQuestion

RAILS = {"wire": ("payments.wire", "wire_domestic"), "international": ("payments.intl", "wire_intl"), "swift": ("payments.intl", "wire_intl"), "ach": ("payments.ach", "ach_credit"),
         "instant": ("payments.instant", "instant"), "check": ("payments.check", "check")}
VERBS = {"approve": "approve", "release": "release", "send": "initiate", "create": "initiate", "initiate": "initiate", "see": "view", "view": "view"}


def _in_scope(scope: list[str] | None, company_id: str | None) -> bool:
    return scope is None or company_id in scope


async def find_user(s: AsyncSession, scope: list[str] | None, text: str, company_id: str | None = None, user_id: str | None = None) -> User:
    """A client user by id, or by a name or login in the question, inside the staff scope. Ambiguous names ask for more."""
    if user_id:
        u = await s.get(User, user_id)
        if not u or u.user_type != "client" or not _in_scope(scope, u.company_id):
            raise AppError("NOT_FOUND", "User not found.")
        return u
    q = select(User).where(User.user_type == "client")
    if company_id:
        q = q.where(User.company_id == company_id)
    if scope is not None:
        q = q.where(User.company_id.in_(scope))
    low = text.lower()
    everyone = (await s.scalars(q)).all()
    words = re.findall(r"[a-z']+", low)
    full = [u for u in everyone if u.display_name.lower() in low or f" {u.login_id.lower()} " in f" {low} "]  # a full name or a sign-in name is the clearest match
    hits = full or [u for u in everyone if u.display_name.split()[0].lower() in words]
    seen: set[tuple[str, str]] = set()
    hits = [u for u in hits if not ((u.display_name, u.company_id) in seen or seen.add((u.display_name, u.company_id)))]  # one row per person
    if not hits:
        raise AppError("NOT_FOUND", "I could not find that user. Give the user's full name or sign-in name, and the company.")
    if len(hits) > 1:
        names = ", ".join(f"{u.display_name} ({u.login_id})" for u in hits[:6])
        raise AppError("VALIDATION_ERROR", f"More than one user matches: {names}. Say which one, or add the company.")
    return hits[0]


# ---- explorer (SAM-211, 212) ----------------------------------------------------------------------------------------------------------------
async def _grants_as_of(s: AsyncSession, user: User, as_of: date | None) -> list[Grant]:
    """Effective-dated grants: created before the date, not yet expired by valid_to, and not revoked before it."""
    rows = (await s.scalars(select(Grant).where(Grant.subject_type == "user", Grant.subject_id == user.id))).all()
    if as_of is None:
        return [g for g in rows if g.status == "active"]
    end = datetime.combine(as_of, datetime.max.time()).replace(tzinfo=utcnow().tzinfo)
    out = []
    for g in rows:
        if g.created_at > end or (g.valid_from and g.valid_from > as_of.isoformat()) or (g.valid_to and g.valid_to < as_of.isoformat()):
            continue
        if g.status == "revoked" and g.updated_at <= end:
            continue
        out.append(g)
    return out


async def user_rights(s: AsyncSession, user: User, as_of: date | None = None) -> dict:
    """What this user can do and why: role permissions, grants (allow and deny) with source. Roles are shown as they are now, because role contents are not versioned; grants are point-in-time."""
    ent = await ents.load(s, user)
    roles = (await s.execute(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id))).scalars().all()
    grants = await _grants_as_of(s, user, as_of)
    items = [{"permission": p, "source": "role", "detail": ", ".join(roles) or "role", "effect": "allow"} for p in sorted(ent.perms)]
    for g in grants:
        items.append({"permission": g.permission_code, "source": "grant", "detail": g.reason or "Direct grant", "effect": g.effect, "valid_to": g.valid_to, "scope": g.data_scope or None, "grant_id": g.id})
    return {"user": {"id": user.id, "name": user.display_name, "login": user.login_id, "company_id": user.company_id, "status": user.status}, "as_of": (as_of or utcnow().date()).isoformat(),
            "roles": list(roles), "items": items, "denies": [i for i in items if i["effect"] == "deny"], "role_note": "Role contents are shown as they are today." if as_of else None}


async def who_has(s: AsyncSession, scope: list[str] | None, company_id: str, permission: str, include_holding: bool = False) -> dict:
    co = await s.get(Company, company_id)
    if not co or not _in_scope(scope, company_id):
        raise AppError("NOT_FOUND", "Company not found.")
    ids = [company_id]
    if include_holding and co.holding_company_id:
        ids = [c for c in (await s.scalars(select(Company.id).where(Company.holding_company_id == co.holding_company_id))).all() if _in_scope(scope, c)]
    out = []
    for cid in ids:
        out += [{**r, "company_id": cid} for r in await eadm.who_can(s, cid, permission)]
    return {"permission": permission, "companies": len(ids), "items": out}


async def resource_access(s: AsyncSession, scope: list[str] | None, account_id: str) -> dict:
    from app.models.accounts import Account

    a = await s.get(Account, account_id)
    if not a or not _in_scope(scope, a.company_id):
        raise AppError("NOT_FOUND", "Account not found.")
    out: dict[str, list[dict]] = {}
    for perm in ("accounts.view", "transfers.internal.initiate", "payments.wire.initiate", "payments.wire.approve", "payments.ach.initiate"):
        out[perm] = await eadm.who_can(s, a.company_id, perm, account_id)
    return {"account_id": account_id, "name": a.nickname or f"Account ending {a.account_number_last4}", "company_id": a.company_id, "permissions": out}


# ---- signed access review export (SAM-213) -----------------------------------------------------------------------------------------------------
def _sign(content_hash: str) -> str:
    return hmac.new(settings.secret_key.encode(), content_hash.encode(), hashlib.sha256).hexdigest()


async def export_review(s: AsyncSession, ctx, scope: list[str] | None, company_id: str, as_of: date | None = None) -> AccessReviewExport:
    co = await s.get(Company, company_id)
    if not co or not _in_scope(scope, company_id):
        raise AppError("NOT_FOUND", "Company not found.")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["company", "user", "login", "status", "permission", "effect", "source", "detail"])
    n = 0
    for u in (await s.scalars(select(User).where(User.company_id == company_id, User.user_type == "client").order_by(User.display_name))).all():
        for it in (await user_rights(s, u, as_of))["items"]:
            w.writerow([co.name, u.display_name, u.login_id, u.status, it["permission"], it["effect"], it["source"], it["detail"]])
            n += 1
    day = (as_of or utcnow().date()).isoformat()
    header = f"# Access review | company={co.name} | as_of={day} | generated_by={ctx.user.display_name} | generated_at={utcnow().isoformat()}\n"
    csv_text = header + buf.getvalue()
    h = hashlib.sha256(csv_text.encode()).hexdigest()
    ex = AccessReviewExport(id=uuid7(), scope_json={"company_id": company_id, "company": co.name}, as_of=day, generated_by=ctx.user_id, generated_by_name=ctx.user.display_name, rows=n, content_csv=csv_text, content_hash=h, signature=_sign(h))
    s.add(ex)
    await s.flush()
    await audit(s, ctx, "config.access_review_exported", "access_review_export", ex.id, after={"rows": n, "as_of": day, "hash": h[:12]}, reason="Access review export", company_id=company_id)
    return ex


def verify_review(ex: AccessReviewExport, supplied_csv: str | None = None) -> dict:
    """The stored copy must match its hash and signature. A supplied copy (a file someone was given) must match the stored one exactly."""
    stored_ok = hashlib.sha256(ex.content_csv.encode()).hexdigest() == ex.content_hash
    sig_ok = hmac.compare_digest(_sign(ex.content_hash), ex.signature)
    copy_ok = None if supplied_csv is None else hashlib.sha256(supplied_csv.encode()).hexdigest() == ex.content_hash
    return {"id": ex.id, "stored_matches_hash": stored_ok, "signature_valid": sig_ok, "copy_matches": copy_ok, "valid": stored_ok and sig_ok and copy_ok is not False, "hash": ex.content_hash, "generated_by": ex.generated_by_name}


def review_pdf(ex: AccessReviewExport) -> bytes:
    from fpdf import FPDF

    p = FPDF()
    p.add_page()
    p.set_font("Helvetica", "B", 14)
    p.cell(0, 8, f"Access review: {ex.scope_json.get('company', '')}", new_x="LMARGIN", new_y="NEXT")
    p.set_font("Helvetica", "", 9)
    for line in (f"As of {ex.as_of}. Generated by {ex.generated_by_name}. {ex.rows} rows.", f"SHA-256 {ex.content_hash}", f"Signature {ex.signature}"):
        p.multi_cell(0, 5, line, new_x="LMARGIN", new_y="NEXT")
    p.ln(2)
    for row in list(csv.reader(io.StringIO(ex.content_csv.split("\n", 1)[1])))[:300]:
        p.multi_cell(0, 4, " | ".join(row)[:150], new_x="LMARGIN", new_y="NEXT")
    return bytes(p.output())


# ---- "why can't ..." trace (SAM-209, 210) -------------------------------------------------------------------------------------------------------
def parse_question(text: str) -> dict:
    """What the staff member means, from plain words. No model call: the verb and the rail are looked up."""
    low = text.lower()
    verb = next((v for w, v in VERBS.items() if re.search(rf"\b{w}", low)), "approve")
    rail = next((r for r in RAILS if r in low), "wire")
    amt = None
    if m := re.search(r"\$?\s?([\d,]{3,})(?:\.\d{2})?\s*(k|m)?\b", low):
        amt = int(float(m.group(1).replace(",", "")) * {"k": 1_000, "m": 1_000_000}.get(m.group(2) or "", 1))
    return {"verb": verb, "rail": rail, "permission": f"{RAILS[rail][0]}.{verb}", "amount": amt}


def _check(name: str, ok: bool | None, detail: str, link: str | None = None) -> dict:
    return {"name": name, "result": "passed" if ok else ("not_checked" if ok is None else "failed"), "detail": detail, "link": link}


async def trace(s: AsyncSession, scope: list[str] | None, user: User, permission: str, rail: str = "wire", amount: int | None = None) -> dict:
    """Walk every layer that can stop the action. Each check is passed, failed or not checked, with the reason in plain words."""
    checks: list[dict] = []
    checks.append(_check("User is active", user.status == "active" and not (user.locked_until and user.locked_until > utcnow()), f"{user.display_name} is {user.status}." + (" Locked after failed sign-ins." if user.locked_until and user.locked_until > utcnow() else ""), f"/backoffice/clients/{user.company_id}"))
    ex = await eadm.explain(s, user, permission)
    dec = ex["decision"]
    blocked = [st for st in ex["steps"] if st["result"] == "blocked" and st["layer"][:1] in "12345"]  # layers 1-5: the bank, product, class of service or company stops it
    explicit_deny = [st for st in ex["steps"] if st["result"] == "blocked" and st.get("grant_id")]
    for st in ex["steps"]:
        checks.append(_check(f"Layer {st['layer']}", st["result"] == "ok", st["detail"]))
    checks.append(_check("Permission granted", bool(dec.get("allowed")), ("Allowed." if dec.get("allowed") else f"{user.display_name} does not have {permission}. {dec.get('explanation') or ''}".strip())))
    # limits and headroom
    prefix, limit_rail = RAILS.get(rail, RAILS["wire"])
    lims = (await s.scalars(select(LimitDef).where(LimitDef.company_id == user.company_id, LimitDef.rail.in_([limit_rail, "*"]), LimitDef.scope.in_(["user", "company"])).order_by(LimitDef.scope.desc()))).all()
    mine = [lm for lm in lims if lm.scope == "company" or lm.scope_id == user.id]
    if amount is not None and mine:
        lm = next((x for x in mine if x.scope == "user"), mine[0])
        if lm.per_txn is not None:
            cap = int(lm.per_txn)
            checks.append(_check("Per-payment limit", amount <= cap, f"The limit is {cap:,} and the payment is {amount:,}." if amount > cap else f"{amount:,} is within the {cap:,} limit.", None))
    else:
        checks.append(_check("Per-payment limit", None if amount is None else True, "No amount was given, so limits were not compared." if amount is None else "No limit applies."))
    # approval policy
    if permission.endswith(".approve"):
        rules = (await s.scalars(select(ApprovalRule).where(ApprovalRule.company_id == user.company_id, ApprovalRule.object_type == "payment", ApprovalRule.active.is_(True)).order_by(ApprovalRule.priority))).all()
        role_names = set((await s.execute(select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id))).scalars().all())
        listed = [r for r in rules if any(user.id in (lv.get("users") or []) or role_names & set(lv.get("roles") or []) for lv in r.levels_json)]
        checks.append(_check("Named in an approval rule", bool(listed), f"{user.display_name} is a listed approver in {len(listed)} of {len(rules)} payment rules." if listed else f"None of the {len(rules)} payment approval rules name {user.display_name} or a role they hold."))
    # session and authentication decisions
    cut = utcnow() - timedelta(days=7)
    last_dec = (await s.scalars(select(AuthDecision).where(AuthDecision.user_id == user.id, AuthDecision.at >= cut, AuthDecision.decision != "allow").order_by(AuthDecision.at.desc()).limit(3))).all()
    acts = (await s.scalars(select(SessionAction).where(SessionAction.user_id == user.id, SessionAction.at >= cut).order_by(SessionAction.at.desc()).limit(3))).all()
    bad = [f"{d.action}: {d.decision}" for d in last_dec] + [f"session {a.action} ({a.trigger})" for a in acts]
    checks.append(_check("Recent session decisions", not bad, ("Recent: " + "; ".join(bad)) if bad else "No step-ups, holds or session actions in the last 7 days."))
    # recent changes from the event store
    evs = (await s.scalars(select(BizEvent).where(BizEvent.occurred_at >= utcnow() - timedelta(days=30), BizEvent.company_id == user.company_id, BizEvent.type.like("entitlement.%")).order_by(BizEvent.occurred_at.desc()).limit(8))).all()
    mine_ev = [e for e in evs if e.subject_id == user.id or user.id in str(e.payload_json)]
    checks.append(_check("Recent changes", True, f"{len(mine_ev)} access change{'s' if len(mine_ev) != 1 else ''} for {user.display_name} in the last 30 days." + ("".join(f" {e.type} on {e.occurred_at:%d %b}." for e in mine_ev[:3]) if mine_ev else "")))
    failed = [c for c in checks if c["result"] == "failed"]
    fix = None
    if failed:
        missing_grant = any(c["name"] == "Permission granted" for c in failed) and not blocked and not explicit_deny
        if missing_grant:
            fix = {"kind": "entitlement_change", "who_can_change": "A company administrator (and a second administrator to approve), or a bank administrator.", "item": {"op": "add_grant", "grant": {"permission_code": permission, "effect": "allow", "subject_type": "user", "subject_id": user.id, "reason": "Drafted by the access explainer"}},
                   "smallest_change": f"Give {user.display_name} the permission {permission}."}
        elif blocked:
            fix = {"kind": "none", "who_can_change": "Company service or class of service settings, changed by the bank.", "smallest_change": blocked[0]["detail"]}
        elif any(c["name"] == "Named in an approval rule" for c in failed):
            fix = {"kind": "approval_rule", "who_can_change": "A company administrator.", "smallest_change": f"Add {user.display_name} or one of their roles to a level of a payment approval rule."}
        elif any(c["name"] == "Per-payment limit" for c in failed):
            fix = {"kind": "limit", "who_can_change": "A company administrator within the bank's cap.", "smallest_change": "Raise the per-payment limit, or split the payment."}
        elif any(c["name"] == "User is active" for c in failed):
            fix = {"kind": "user_status", "who_can_change": "A company administrator or the support desk.", "smallest_change": "Unlock or reactivate the user."}
    return {"user": {"id": user.id, "name": user.display_name, "login": user.login_id, "company_id": user.company_id}, "permission": permission, "allowed": not failed, "checks": checks, "fix": fix,
            "summary": (f"{user.display_name} cannot {permission.split('.')[-1]} this because: {failed[0]['detail']}" if failed else f"Nothing stops {user.display_name}; every check passed.")}


async def draft_fix(s: AsyncSession, ctx, user: User, item: dict, summary: str):
    """SAM-210: a draft entitlement change for the client to review. It is a draft: nothing applies until the client's own administrators submit and approve it."""
    from app.models.ent2 import EntitlementChange

    sim = await eadm.simulate(s, user, [item])
    ch = EntitlementChange(id=uuid7(), company_id=user.company_id, target_user_id=user.id, items_json=[item], simulate_json=sim, sod_json=sim.get("sod", []), status="draft", requested_by=ctx.user_id, approvals_json=[], created_by=ctx.user_id,
                           summary=summary[:300], diff_json={"drafted_by_staff": ctx.user_id})
    s.add(ch)
    await s.flush()
    await audit(s, ctx, "entitlement.change_drafted_by_staff", "entitlement_change", ch.id, after={"user": user.login_id, "items": 1}, reason="Drafted from the access explainer", company_id=user.company_id)
    return ch


# ---- unified work queue (SAM-214) and knowledge gaps (SAM-216) ----------------------------------------------------------------------------------
async def work_queue(s: AsyncSession, scope: list[str] | None, kinds: list[str] | None = None, status: str | None = None) -> list[dict]:
    from app.models.comms import CrmCase, MessageThread
    from app.models.identity2 import AccessFlag
    from app.models.onboarding import OnboardingCase

    items: list[dict] = []

    def ok(c: str | None) -> bool:
        return _in_scope(scope, c)

    for t in (await s.scalars(select(MessageThread).order_by(MessageThread.created_at.desc()).limit(100))).all():
        if ok(t.company_id):
            items.append({"kind": "call_request" if t.kind == "call" else "message", "id": t.id, "title": t.subject, "company_id": t.company_id, "status": t.status, "at": t.created_at.isoformat(), "link": "/backoffice/crm"})
    for c in (await s.scalars(select(CrmCase).order_by(CrmCase.created_at.desc()).limit(100))).all():
        if ok(c.company_id):
            items.append({"kind": "service_request", "id": c.id, "title": c.subject, "company_id": c.company_id, "status": c.status, "at": c.created_at.isoformat(), "link": "/backoffice/crm"})
    for o in (await s.scalars(select(OnboardingCase).where(OnboardingCase.status.in_(["open", "blocked"])).order_by(OnboardingCase.created_at.desc()).limit(100))).all():
        items.append({"kind": "onboarding_task", "id": o.id, "title": f"Onboarding {o.reference}: {o.stage}", "company_id": None, "status": o.status, "at": o.created_at.isoformat(), "link": "/backoffice/sam/onboarding"})
    for f in (await s.scalars(select(AccessFlag).where(AccessFlag.status.in_(["open", "claimed"])).order_by(AccessFlag.opened_at.desc()).limit(100))).all():
        items.append({"kind": "certification_item", "id": f.id, "title": f"Certify {f.kind} access", "company_id": None, "status": f.status, "at": f.opened_at.isoformat(), "link": "/backoffice/sam/access"})
    if kinds:
        items = [i for i in items if i["kind"] in kinds]
    if status:
        items = [i for i in items if i["status"] == status]
    return sorted(items, key=lambda i: i["at"], reverse=True)


TOPICS = [("entitlement", r"approve|release|permission|access|entitle|limit"), ("login", r"login|sign in|password|locked|passkey|token|mfa"), ("payment", r"payment|wire|ach|transfer|held|rejected"), ("report", r"report|statement|export")]


def topic_of(text: str) -> str:
    low = text.lower()
    return next((t for t, p in TOPICS if re.search(p, low)), "other")


async def log_question(s: AsyncSession, ctx, text: str, answered: bool, agent: str, company_id: str | None) -> SupportQuestion:
    q = SupportQuestion(id=uuid7(), asked_by=ctx.user_id, company_id=company_id, question=text[:400], topic=topic_of(text), answered=answered, agent_code=agent, assisted=answered)
    s.add(q)
    return q


async def knowledge_gaps(s: AsyncSession, weeks: int = 1) -> list[dict]:
    """Questions the assistant could not answer, grouped by topic, each with a suggested help article title and sample questions."""
    cut = utcnow() - timedelta(weeks=weeks)
    rows = (await s.scalars(select(SupportQuestion).where(SupportQuestion.answered.is_(False), SupportQuestion.created_at >= cut))).all()
    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(r.topic, []).append(r.question)
    return [{"topic": t, "count": len(qs), "samples": qs[:3], "suggested_article": f"How to handle {t} questions"} for t, qs in sorted(groups.items(), key=lambda kv: -len(kv[1]))]


def top_words(texts: list[str], n: int = 5) -> list[str]:
    return [w for w, _ in Counter(w for t in texts for w in re.findall(r"[a-z]{4,}", t.lower())).most_common(n)]


_ = (PERM_SERVICE, UserSession, date)
