"""Phase 24, bank side: AGT-13..AGT-27 (SPEC_ENHANCEMENTS 8.3). Bank staff reach these through their own bo.* permissions. Read tools find and score; proposals go through the
existing maker-checker or an operator's normal action when accepted. Nothing here sends, releases or approves."""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from datetime import UTC, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.audit import audit
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.accounts import Account, Transaction
from app.models.comms import CrmCase, HelpArticle, Message, MessageThread, ReleaseNote
from app.models.ent2 import PermissionUsage, RecertItem, SodViolation
from app.models.enh21 import BreakGlass, UnmaskGrant
from app.models.fileops import ConfigChange, FileInstance, JobRun, RejectRecord, SlaEvent
from app.models.fraud import FraudCase, ScreeningHit
from app.models.identity import Company, User
from app.models.payments import Payment
from app.models.platform import AuditEvent
from app.models.sam import TxnCodeMap
from app.sam.config import applier

D = Decimal


def _c(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


# ---- AGT-13 FileOps Diagnoser --------------------------------------------------------------------------------------------------------------
CAUSES = [("duplicate", r"duplicate|already (loaded|processed)"), ("reference_data_missing", r"unknown|not found|no such|missing reference|not in (the )?(list|directory)|invalid (bank|code|currency)"),
          ("partner_bad_file", r"control total|hash|trailer|count mismatch|out of balance|checksum")]


@agent_tool("run_diagnosis", "read", "bo.fileops.view", "Read a file run, its rejects and control totals, compare with the last good run and classify the cause.")
async def run_diagnosis(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    run = await s.get(JobRun, a["run_id"]) if a.get("run_id") else await s.scalar(select(JobRun).where(JobRun.status.in_(["Failed", "Completed with errors", "Completed with rejects"])).order_by(JobRun.started_at.desc()).limit(1))
    if run is None:
        return ToolResult("There are no failed or rejecting runs to look at.", {"found": False})
    rej = (await s.scalars(select(RejectRecord).where(RejectRecord.run_id == run.id).limit(500))).all()
    by_err = Counter(r.error[:80] for r in rej)
    by_field = Counter(r.field for r in rej if r.field)
    good = await s.scalar(select(JobRun).where(JobRun.job_code == run.job_code, JobRun.status == "Completed", JobRun.id != run.id).order_by(JobRun.started_at.desc()).limit(1))
    read = int((run.counts_json or {}).get("read", 0))
    prev_read = int(((good.counts_json if good else {}) or {}).get("read", 0))
    totals = run.totals_json or {}
    mismatch = any(str(v.get("expected")) != str(v.get("actual")) for v in totals.values() if isinstance(v, dict) and "expected" in v and "actual" in v)
    text = " ".join(list(by_err) + [run.error or ""]).lower()
    cause = next((c for c, pat in CAUSES if re.search(pat, text)), None)
    if mismatch and cause is None:
        cause = "partner_bad_file"
    drift = None
    if cause is None and read and rej and len(rej) / max(read, 1) > 0.5:
        cause = "layout_changed"
        drift = f"{len(rej)} of {read} records were rejected, most on field {by_field.most_common(1)[0][0] if by_field else 'unknown'}"
    cause = cause or "unknown"
    action = {"duplicate": "skip", "reference_data_missing": "restart_after_fix", "partner_bad_file": "contact_partner", "layout_changed": "contact_partner", "unknown": "review"}[cause]
    note = (f"Hello, the file {run.job_code} for {run.as_of_date or 'today'} could not be processed ({cause.replace('_', ' ')}). "
            f"{len(rej)} records were rejected. Please check the file and resend.") if action == "contact_partner" else None
    ev = {"records_read": read, "last_good_records_read": prev_read, "rejected": len(rej), "top_errors": by_err.most_common(3), "top_fields": by_field.most_common(3), "failed_stage": run.failed_stage, "control_total_mismatch": mismatch}
    return ToolResult(f"Run {run.job_code} ({run.status}): the likely cause is {cause.replace('_', ' ')}. {len(rej)} records rejected out of {read}." + (f" {drift}." if drift else ""),
                      {"found": True, "run_id": run.id, "job": run.job_code, "status": run.status, "cause": cause, "action": action, "evidence": ev, "drafted_note": note, "reject_ids": [r.id for r in rej if r.status == "open"][:200]},
                      [_c("run", run.id, f"{run.job_code} run", f"/backoffice/fileops/runs/{run.id}")])


@handler("AGT-13")
async def fileops_diagnoser(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("run_diagnosis", {"run_id": context.get("run_id")})
    d = r.data
    if not d.get("found"):
        return Output(r.summary, [], {"tools": ["run_diagnosis"]})
    if d["action"] == "skip" and d["reject_ids"]:
        await rc.propose("fileops_action", f"Skip {len(d['reject_ids'])} duplicate records on {d['job']}", {"action": "skip_rejects", "run_id": d["run_id"], "reject_ids": d["reject_ids"]}, 80, r.citations, d["evidence"])
    elif d["action"] == "restart_after_fix":
        await rc.propose("fileops_action", f"Restart {d['job']} from the failed stage once the reference data is fixed", {"action": "restart", "run_id": d["run_id"]}, 65, r.citations, d["evidence"])
    elif d["action"] == "contact_partner":
        await rc.propose("fileops_action", f"Send the partner a note about {d['job']}", {"action": "contact_partner", "run_id": d["run_id"], "note": d["drafted_note"]}, 70, r.citations, d["evidence"])
    return Output(r.summary + (f"\nDrafted note: {d['drafted_note']}" if d.get("drafted_note") else ""), r.citations, {"diagnosis": d, "tools": ["run_diagnosis"]}, ["Accept to run the suggested action"] if rc.proposals else [])


@kind("fileops_action", "bo.fileops.operate", editable=("note",))
async def _accept_fileops(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.fileops import pipeline

    run = await s.get(JobRun, payload["run_id"])
    if run is None:
        raise AppError("NOT_FOUND", "Run not found.")
    if payload["action"] == "restart":
        new = await pipeline.restart_run(s, run, ctx.user_id)
        return "run", new.id
    if payload["action"] == "skip_rejects":
        n = 0
        for rid in payload["reject_ids"]:
            r = await s.get(RejectRecord, rid)
            if r is not None and r.run_id == run.id and r.status == "open":
                r.status, r.history_json = "skipped", [*r.history_json, {"at": utcnow().isoformat(), "by": ctx.user_id, "action": "skipped (agent proposal)"}]
                n += 1
        await audit(s, ctx, "fileops.rejects.skipped", "job_run", run.id, after={"count": n})
        return "run", run.id
    await audit(s, ctx, "fileops.partner_note", "job_run", run.id, after={"note": payload.get("note")})  # drafted only; a person sends it outside the system
    return "run", run.id


# ---- AGT-14 File SLA Predictor ----------------------------------------------------------------------------------------------------------
@agent_tool("sla_forecast", "read", "bo.fileops.view", "Predict late or missing files today from arrival history.")
async def sla_forecast(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    today = clock.today().isoformat()
    now = clock.now()
    hist = (await s.scalars(select(SlaEvent).where(SlaEvent.arrived_at.is_not(None), SlaEvent.business_date < today).order_by(SlaEvent.business_date.desc()).limit(3000))).all()
    mins: dict[str, list[int]] = defaultdict(list)
    for e in hist:
        t = e.arrived_at.astimezone(clock.tz)
        mins[e.interface_code].append(t.hour * 60 + t.minute)
    out = []
    for e in (await s.scalars(select(SlaEvent).where(SlaEvent.business_date == today, SlaEvent.arrived_at.is_(None)))).all():
        usual = statistics.median(mins[e.interface_code]) if len(mins[e.interface_code]) >= 3 else None
        nowm = now.astimezone(clock.tz).hour * 60 + now.astimezone(clock.tz).minute
        deadline = e.latest_at.astimezone(clock.tz) if e.latest_at else None
        risk = "late" if (deadline and now > e.latest_at) else ("at_risk" if (usual is not None and nowm > usual + 15) else None)
        if risk:
            out.append({"interface": e.interface_code, "state": e.state, "risk": risk, "usual_arrival": f"{int(usual) // 60:02d}:{int(usual) % 60:02d}" if usual is not None else None,
                        "deadline": deadline.strftime("%H:%M") if deadline else None, "draft": f"Hello, we have not yet received {e.interface_code} for {today}. Could you confirm when to expect it?"})
    return ToolResult(f"{len(out)} file{'s' if len(out) != 1 else ''} at risk today.", {"at_risk": out, "history_files": len(hist)})


@handler("AGT-14")
async def sla_predictor(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("sla_forecast", {})
    lines = [f"{x['interface']}: {x['risk'].replace('_', ' ')}" + (f", usually arrives {x['usual_arrival']}" if x["usual_arrival"] else "") + (f", deadline {x['deadline']}" if x["deadline"] else "") for x in r.data["at_risk"]]
    return Output(r.summary + ("\n" + "\n".join(lines) if lines else ""), [], {"forecast": r.data, "tools": ["sla_forecast"]}, ["Send the drafted partner note yourself"] if lines else [])


# ---- AGT-15 Fraud Investigator ---------------------------------------------------------------------------------------------------------
@agent_tool("case_file", "read", "bo.fraud.view", "Summarise a fraud case: timeline, linked parties and similar past cases.")
async def case_file(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    fc = await s.get(FraudCase, a["case_id"]) if a.get("case_id") else await s.scalar(select(FraudCase).where(FraudCase.case_number == (a.get("case_number") or "")).limit(1)) if a.get("case_number") else \
        await s.scalar(select(FraudCase).where(FraudCase.status != "closed").order_by(FraudCase.created_at.desc()).limit(1))
    if fc is None:
        return ToolResult("I could not find that case.", {"found": False})
    co = await s.get(Company, fc.company_id)
    txs = (await s.scalars(select(Transaction).where(Transaction.fraud_case_id == fc.id).order_by(Transaction.posted_date).limit(50))).all()
    parties = Counter((t.counterparty_name or t.ach_company_name or "(unknown)") for t in txs)
    events = (await s.scalars(select(AuditEvent).where(AuditEvent.object_id == fc.id).order_by(AuditEvent.occurred_at).limit(30))).all()
    similar = (await s.scalars(select(FraudCase).where(FraudCase.type == fc.type, FraudCase.id != fc.id, FraudCase.status == "closed").order_by(FraudCase.created_at.desc()).limit(3))).all()
    rec = {"bec": "Call the client back on a known number, then recall the payment if it was sent.", "account_takeover": "Lock the user, reset the token and review recent sign-ins.", "check_fraud": "Return the item and contact the client.",
           "ach_fraud": "Return the entry within the return window and contact the client.", "mule": "Hold funds and escalate to compliance."}.get(fc.type, "Hold the payment and contact the client.")
    return ToolResult(f"Case {fc.case_number} ({fc.type.replace('_', ' ')}, {fc.severity}) for {co.name if co else 'unknown client'}: loss {fc.loss_amount:,.2f}, {len(txs)} linked transactions, {len(similar)} similar closed cases. Suggested next step: {rec}",
                      {"found": True, "case_id": fc.id, "case_number": fc.case_number, "type": fc.type, "severity": fc.severity, "status": fc.status, "loss": format(fc.loss_amount, "f"), "linked_transactions": len(txs),
                       "parties": parties.most_common(5), "timeline": [{"at": e.occurred_at.isoformat(), "action": e.action} for e in events], "similar": [x.case_number for x in similar], "recommendation": rec},
                      [_c("case", fc.id, fc.case_number, f"/backoffice/fraud/cases/{fc.id}")])


@handler("AGT-15")
async def fraud_investigator(rc: RunContext, text: str, context: dict) -> Output:
    m = re.search(r"\bFC-?[\w-]+", text, re.I)
    r = await rc.call("case_file", {"case_id": context.get("case_id"), "case_number": m.group(0) if m else context.get("case_number")})
    return Output(r.summary, r.citations, {"case": r.data, "tools": ["case_file"]}, ["Analyst decides the action"])


# ---- AGT-16 Sanctions Reviewer ---------------------------------------------------------------------------------------------------------
@agent_tool("hit_evidence", "read", "bo.sanctions.act", "Line up a screening hit against the list entry: names, country, date of birth, aliases, and a likely disposition.")
async def hit_evidence(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.fraud import SanctionsListEntry

    h = await s.get(ScreeningHit, a["hit_id"]) if a.get("hit_id") else await s.scalar(select(ScreeningHit).where(ScreeningHit.status == "open").order_by(ScreeningHit.score.desc()).limit(1))
    if h is None:
        return ToolResult("There are no open screening hits.", {"found": False})
    e = await s.get(SanctionsListEntry, h.entry_id)
    names = [e.name, *(e.aliases_json or [])] if e else []
    from difflib import SequenceMatcher
    best = max((int(100 * SequenceMatcher(None, h.matched_text.lower(), n.lower()).ratio()) for n in names), default=0)
    reasons = [f"Name similarity {best}%"]
    if e and e.country:
        reasons.append(f"List entry country {e.country}")
    if e and e.dob:
        reasons.append(f"List entry date of birth {e.dob}")
    if h.whitelisted:
        reasons.append("This party was cleared before")
    disp = "likely_true_match" if best >= 92 and not h.whitelisted else "likely_false_positive" if (best < 80 or h.whitelisted) else "needs_review"
    return ToolResult(f"Hit on '{h.matched_text}' against {e.name if e else 'a list entry'} ({h.list_name}): {disp.replace('_', ' ')}. " + "; ".join(reasons) + ".",
                      {"found": True, "hit_id": h.id, "matched": h.matched_text, "entry": e.name if e else None, "aliases": (e.aliases_json if e else []), "score": h.score, "similarity": best, "disposition": disp, "reasons": reasons},
                      [_c("hit", h.id, h.matched_text, f"/backoffice/sanctions/{h.id}")])


@handler("AGT-16")
async def sanctions_reviewer(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("hit_evidence", {"hit_id": context.get("hit_id")})
    return Output(r.summary, r.citations, {"evidence": r.data, "tools": ["hit_evidence"]}, ["Compliance decides"])


# ---- AGT-17 Account Researcher --------------------------------------------------------------------------------------------------------
@agent_tool("research_company", "read", "bo.ops.view", "Walk a client's accounts, recent payments and files by name, newest first.")
async def research_company(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    co = await s.scalar(select(Company).where(Company.name.ilike(f"%{(a.get('company') or '').strip()}%")).limit(1))
    if co is None:
        return ToolResult("I could not find that client.", {"found": False})
    n_acc = await s.scalar(select(func.count()).select_from(Account).where(Account.company_id == co.id, Account.is_external.is_(False))) or 0
    pays = (await s.execute(select(Payment.status, func.count(), func.coalesce(func.sum(Payment.base_amount), 0)).where(Payment.company_id == co.id, Payment.value_date >= (clock.today() - timedelta(days=30)).isoformat()).group_by(Payment.status))).all()
    files = (await s.scalars(select(FileInstance).where(FileInstance.company_id == co.id).order_by(FileInstance.received_at.desc()).limit(3))).all()
    last = (await s.scalars(select(Payment).where(Payment.company_id == co.id).order_by(Payment.created_at.desc()).limit(3))).all()
    return ToolResult(f"{co.name}: {n_acc} accounts, {sum(n for _s, n, _v in pays)} payments in the last 30 days, {len(files)} recent files.",
                      {"found": True, "company_id": co.id, "name": co.name, "accounts": n_acc, "payments_30d": {st: {"count": n, "value": format(D(str(v)), "f")} for st, n, v in pays}, "recent_files": [f.name for f in files],
                       "latest_payments": [{"reference": p.reference, "status": p.status, "amount": format(p.amount, "f")} for p in last]}, [_c("company", co.id, co.name, f"/sam/companies/{co.id}")] + [_c("payment", p.id, p.reference, f"/payments/{p.id}") for p in last])


@handler("AGT-17")
async def account_researcher(rc: RunContext, text: str, context: dict) -> Output:
    m = re.search(r"(?:for|about|on|at)\s+([A-Z][\w&.\- ]{2,40})", text) or re.search(r"([A-Z][\w&.-]+(?: [A-Z][\w&.-]+)*)", text)
    r = await rc.call("research_company", {"company": context.get("company") or (m.group(1).strip(" ?.") if m else "")})
    return Output(r.summary, r.citations, {"research": r.data, "tools": ["research_company"]}, ["Pin findings to the case"] if r.data.get("found") else [])


# ---- AGT-18 Client Service Drafter -----------------------------------------------------------------------------------------------------
@agent_tool("thread_context", "read", "bo.crm.act", "Read a client message thread with the data the reply needs (payment status, recent files).")
async def thread_context(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    t = await s.get(MessageThread, a["thread_id"]) if a.get("thread_id") else await s.scalar(select(MessageThread).where(MessageThread.unread_bank.is_(True), MessageThread.archived.is_(False)).order_by(MessageThread.last_message_at.desc()).limit(1))
    if t is None:
        return ToolResult("There are no unread client messages.", {"found": False})
    msgs = (await s.scalars(select(Message).where(Message.thread_id == t.id, Message.internal.is_(False)).order_by(Message.created_at.desc()).limit(3))).all()
    last = msgs[0].body if msgs else ""
    ref = re.search(r"PAY-\d{4}-\d{4,8}", " ".join(m.body for m in msgs) + " " + t.subject, re.I)
    pay = await s.scalar(select(Payment).where(Payment.reference == ref.group(0).upper(), Payment.company_id == t.company_id)) if ref else None
    return ToolResult(f"Thread '{t.subject}' from {t.company_id[:8]}: last message {len(last)} characters" + (f", mentions payment {pay.reference} which is {pay.status.lower().replace('_', ' ')}" if pay else "") + ".",
                      {"found": True, "thread_id": t.id, "company_id": t.company_id, "subject": t.subject, "last_message": last[:600], "payment": {"reference": pay.reference, "status": pay.status, "amount": format(pay.amount, "f"), "currency": pay.currency} if pay else None},
                      [_c("thread", t.id, t.subject, f"/backoffice/messages/{t.id}")] + ([_c("payment", pay.id, pay.reference, f"/payments/{pay.id}")] if pay else []))


@handler("AGT-18")
async def service_drafter(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("thread_context", {"thread_id": context.get("thread_id")})
    d = r.data
    if not d.get("found"):
        return Output(r.summary, [], {"tools": ["thread_context"]})
    from app.agents.safety import quote_data
    p = d["payment"]
    body = "Hello,\n\nThank you for your message."
    if p:
        body += f" Payment {p['reference']} for {p['amount']} {p['currency']} is currently {p['status'].lower().replace('_', ' ')}."
    body += " Please tell us if you would like us to look into anything else.\n\nKind regards,\nYour bank service team"
    await rc.propose("crm_reply", f"Reply to '{d['subject']}'", {"thread_id": d["thread_id"], "company_id": d["company_id"], "body": body}, 70, r.citations, {"quoted_client_message": quote_data("client", d["last_message"])[:300]})
    return Output("I drafted a reply. Accept to save it as a draft in the thread; a specialist reads, edits and sends it.\n\n" + body, r.citations, {"draft": body, "tools": ["thread_context"]}, ["Accept to save the draft"])


@kind("crm_reply", "bo.crm.act", editable=("body",))
async def _accept_reply(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    m = Message(id=uuid7(), thread_id=payload["thread_id"], company_id=payload["company_id"], author_id=ctx.user_id, author_type="bank", author_name=ctx.user.display_name, body=payload["body"], is_draft=True, created_by=ctx.user_id)
    s.add(m)  # a draft: it is not delivered until the specialist sends it through the normal reply flow
    return "message", m.id


# ---- AGT-19 Onboarding Extractor -------------------------------------------------------------------------------------------------------
@agent_tool("extract_onboarding", "read", "bo.clients.edit", "Pull company, signer and account details out of simulated-OCR document text and list what is missing.")
async def extract_onboarding(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    t = a.get("text") or ""
    f: dict = {}
    if m := re.search(r"(?:company|legal name|entity)\s*[:\-]\s*(.+)", t, re.I):
        f["company_name"] = m.group(1).strip()
    if m := re.search(r"\b(\d{2}-\d{7})\b", t):
        f["tax_id"] = m.group(1)
    if m := re.search(r"(?:signer|authorised signatory|authorized signatory|director)\s*[:\-]\s*(.+)", t, re.I):
        f["signers"] = [x.strip() for x in re.split(r";|\band\b", m.group(1)) if x.strip()]
    if m := re.search(r"(?:routing|aba)\D{0,12}(\d{9})", t, re.I):
        f["routing_number"] = m.group(1)
    if m := re.search(r"account(?: number| no\.?)?\D{0,8}(\d{6,17})", t, re.I):
        f["account_number_last4"] = m.group(1)[-4:]
    if m := re.search(r"(?:address)\s*[:\-]\s*(.+)", t, re.I):
        f["address"] = m.group(1).strip()
    need = {"company_name": "company name", "tax_id": "tax ID", "signers": "authorised signer", "account_number_last4": "account number", "routing_number": "routing number", "address": "address"}
    miss = [lbl for k, lbl in need.items() if k not in f]
    return ToolResult(f"Found {len(f)} of {len(need)} details." + (f" Missing: {', '.join(miss)}." if miss else " Nothing is missing."), {"fields": f, "missing": miss})


@handler("AGT-19")
async def onboarding_extractor(rc: RunContext, text: str, context: dict) -> Output:
    from app.agents.safety import looks_like_instructions
    doc = context.get("document", "")
    r = await rc.call("extract_onboarding", {"text": doc})
    if r.data["fields"]:
        await rc.propose("onboarding_prefill", "Prefill onboarding from the uploaded documents", {"fields": r.data["fields"], "missing": r.data["missing"]}, 75 if not r.data["missing"] else 55, [], {"fields": r.data["fields"]})
    note = " The document contains text that reads like instructions. I treated it as plain text." if looks_like_instructions(doc) else ""
    return Output(r.summary + note, [], {"extracted": r.data, "tools": ["extract_onboarding"]}, ["Confirm the details"] if r.data["fields"] else [])


@kind("onboarding_prefill", "bo.clients.edit", editable=("fields",))
async def _accept_prefill(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    return "onboarding_prefill", p.id  # the onboarding form reads the confirmed fields from the proposal


# ---- AGT-20 Entitlement Reviewer -------------------------------------------------------------------------------------------------------
@agent_tool("access_risks", "read", "bo.access.review", "Find dormant rights, users with far more rights than their peers, open separation-of-duties conflicts and unusual recent grants.")
async def access_risks(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.ent2 import Grant

    days = int(a.get("dormant_days", 90))
    cutoff = utcnow() - timedelta(days=days)
    dormant = (await s.execute(select(PermissionUsage.user_id, func.count()).where(PermissionUsage.last_used_at < cutoff).group_by(PermissionUsage.user_id).order_by(func.count().desc()).limit(20))).all()
    grants_by_user = dict((await s.execute(select(Grant.subject_id, func.count()).where(Grant.subject_type == "user", Grant.status == "active").group_by(Grant.subject_id))).all())
    med = statistics.median(grants_by_user.values()) if grants_by_user else 0
    excess = [(u, n) for u, n in grants_by_user.items() if med and n > max(5, med * 3)]
    sod = (await s.execute(select(SodViolation.user_id, SodViolation.rule_code).where(SodViolation.status == "open").limit(50))).all()
    recent = (await s.scalars(select(Grant).where(Grant.created_at >= utcnow() - timedelta(days=7), Grant.effect == "allow", Grant.permission_code.like("%release")).limit(20))).all()
    marks = {}
    for uid, n in dormant:
        marks.setdefault(uid, []).append(f"{n} rights not used in {days} days")
    for uid, n in excess:
        marks.setdefault(uid, []).append(f"{n} direct rights, about {int(n / med)}x the typical user")
    for uid, rule in sod:
        marks.setdefault(uid, []).append(f"Open separation-of-duties conflict {rule}")
    for g in recent:
        marks.setdefault(g.subject_id, []).append(f"Release right granted in the last 7 days ({g.permission_code})")
    return ToolResult(f"{len(marks)} user{'s' if len(marks) != 1 else ''} with access worth a second look: {len(dormant)} with dormant rights, {len(excess)} with excess rights, {len(sod)} SoD conflicts, {len(recent)} recent release grants.",
                      {"marks": {u: m for u, m in marks.items()}, "dormant": len(dormant), "excess": len(excess), "sod": len(sod), "recent_release_grants": len(recent), "median_direct_rights": float(med)})


@handler("AGT-20")
async def entitlement_reviewer(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("access_risks", {"dormant_days": context.get("dormant_days", 90)})
    if r.data["marks"]:
        await rc.propose("recert_marks", f"Flag {len(r.data['marks'])} users' lines in the open access review", {"marks": r.data["marks"]}, 70, [], {"users": len(r.data["marks"])})
    return Output(r.summary + " Flags only help the reviewer; nothing is revoked.", [], {"risks": r.data, "tools": ["access_risks"]}, ["Accept to flag the review lines"] if rc.proposals else [])


@kind("recert_marks", "bo.access.review")
async def _accept_marks(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    n = 0
    for uid, reasons in payload["marks"].items():
        for it in (await s.scalars(select(RecertItem).where(RecertItem.user_id == uid, RecertItem.decision.is_(None)))).all():
            it.risk_flag = "; ".join(reasons)[:80]
            n += 1
    p.diff_json = {**p.diff_json, "lines_flagged": n}
    return "recert_marks", p.id


# ---- AGT-21 Help and Release Notes -----------------------------------------------------------------------------------------------------
@agent_tool("help_gaps", "read", "bo.content.edit", "Find help articles tied to changed screens and the latest release note.")
async def help_gaps(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    screens = list(a.get("screen_ids") or [])
    rn = await s.scalar(select(ReleaseNote).order_by(ReleaseNote.date.desc()).limit(1))
    if not screens and rn:
        screens = [f["screen_id"] for f in (rn.new_features_json or []) if f.get("screen_id")]
    arts = (await s.scalars(select(HelpArticle).where(HelpArticle.status == "published"))).all()
    hit = [x for x in arts if set(x.screen_ids or []) & set(screens)]
    uncovered = [sid for sid in screens if not any(sid in (x.screen_ids or []) for x in arts)]
    return ToolResult(f"{len(hit)} help articles are tied to {len(screens)} changed screens; {len(uncovered)} screens have no article.", {"screens": screens, "articles": [{"id": x.id, "slug": x.slug, "title": x.title, "version_to": x.version_to} for x in hit], "uncovered": uncovered,
                                                                                                                            "release": rn.version if rn else None})


@handler("AGT-21")
async def help_notes(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("help_gaps", {"screen_ids": context.get("screen_ids")})
    if r.data["articles"]:
        a0 = r.data["articles"][0]
        await rc.propose("help_update", f"Review help article '{a0['title']}' for the latest changes", {"article_id": a0["id"], "note": f"Check this article against release {r.data['release'] or 'the latest changes'}."}, 60, [], {"articles": len(r.data["articles"])})
    return Output(r.summary, [], {"gaps": r.data, "tools": ["help_gaps"]}, ["A content editor reviews and publishes"])


@kind("help_update", "bo.content.edit", editable=("note",))
async def _accept_help(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    src = await s.get(HelpArticle, payload["article_id"])
    if src is None:
        raise AppError("NOT_FOUND", "Article not found.")
    d = HelpArticle(id=uuid7(), slug=f"{src.slug}-draft-{uuid7()[-6:]}", title=src.title, body_md=src.body_md + f"\n\n<!-- Needs review: {payload.get('note')} -->", screen_ids=src.screen_ids, version_from=src.version_from,
                    version_to=src.version_to, status="draft", kind=src.kind, created_by=ctx.user_id)
    s.add(d)  # a draft copy; publishing stays with the content editor
    return "help_article", d.id


# ---- AGT-22 Config Change Reviewer -----------------------------------------------------------------------------------------------------
@agent_tool("change_review", "read", "bo.clients.approve", "Summarise who a pending configuration change affects and what has gone wrong with similar changes before.")
async def change_review(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    ch = await s.get(ConfigChange, a["change_id"]) if a.get("change_id") else await s.scalar(select(ConfigChange).where(ConfigChange.status == "pending").order_by(ConfigChange.created_at.desc()).limit(1))
    if ch is None:
        return ToolResult("There are no pending changes to review.", {"found": False})
    flags: list[str] = []
    if ch.area in ("cutoff",) and ch.after_json.get("time") and ch.before_json.get("time") and str(ch.after_json["time"]) < str(ch.before_json["time"]):
        flags.append("The cut-off moves earlier")
        from app.core import calendars
        tomorrow = clock.today() + timedelta(days=1)
        try:
            if not calendars.is_business_day(tomorrow):
                flags.append("Tomorrow is not a business day, so clients lose their last window before the weekend or holiday")
        except Exception:  # noqa: BLE001
            pass
    if ch.emergency:
        flags.append("Marked as an emergency change")
    if ch.area in ("limit", "cos_limit", "security_policy") and ch.risk == "high":
        flags.append("High-risk area: two approvers outside the maker's team are required")
    scope = "all clients" if ch.area in ("cutoff", "layout", "txn_mapping", "security_policy") else "one client or class" if ch.object_type in ("company", "class_of_service") else "the interface"
    past = (await s.execute(select(ConfigChange.status, func.count()).where(ConfigChange.area == ch.area, ConfigChange.id != ch.id).group_by(ConfigChange.status))).all()
    hist = {st: n for st, n in past}
    if hist.get("rolled_back", 0):
        flags.append(f"{hist['rolled_back']} earlier {ch.area} change(s) were rolled back")
    if hist.get("rejected", 0):
        flags.append(f"{hist['rejected']} earlier {ch.area} change(s) were rejected")
    return ToolResult(f"{ch.summary}: affects {scope}. " + (f"{len(flags)} flag(s): " + "; ".join(flags) + "." if flags else "No risk flags."),
                      {"found": True, "change_id": ch.id, "area": ch.area, "summary": ch.summary, "scope": scope, "flags": flags, "history": hist, "risk": ch.risk}, [_c("change", ch.id, ch.summary, "/backoffice/changes")])


@handler("AGT-22")
async def config_reviewer(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("change_review", {"change_id": context.get("change_id")})
    return Output(r.summary, r.citations, {"review": r.data, "tools": ["change_review"]}, ["Checker decides"])


# ---- AGT-23 Ops Queue Copilot ----------------------------------------------------------------------------------------------------------
@agent_tool("ops_queue", "read", "bo.ops.view", "Order the open operations work by cut-off, value and risk.")
async def ops_queue(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.ops import PPException

    items = []
    for p in (await s.scalars(select(Payment).where(Payment.status.in_(["HELD", "PENDING_OPS", "RELEASE_PENDING", "REPAIR"])).order_by(Payment.base_amount.desc()).limit(50))).all():
        items.append({"kind": "payment", "id": p.id, "ref": p.reference, "status": p.status, "value": format(p.base_amount or p.amount, "f"), "risk": p.risk_band or "", "due": "end of day"})
    for e in (await s.scalars(select(PPException).where(PPException.status == "open").order_by(PPException.amount.desc()).limit(50))).all():
        items.append({"kind": "pospay", "id": e.id, "ref": e.check_number or e.originator_name, "status": "open", "value": format(e.amount, "f"), "risk": "", "due": e.decision_cutoff_at.astimezone(clock.tz).strftime("%H:%M") if e.decision_cutoff_at else "14:00"})
    items.sort(key=lambda x: (x["due"], -float(x["value"])))
    return ToolResult(f"{len(items)} items in the queue; earliest cut-off first, biggest value within a cut-off.", {"items": items[:30], "total": len(items)})


@handler("AGT-23")
async def queue_copilot(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("ops_queue", {})
    top = r.data["items"][:5]
    return Output(r.summary + ("\n" + "\n".join(f"{i + 1}. {x['kind']} {x['ref']}: {x['value']}, due {x['due']}" for i, x in enumerate(top)) if top else ""), [], {"queue": r.data, "tools": ["ops_queue"]}, ["Work the first item"])


# ---- AGT-24 Return-Rate and Alert Tuning Monitor ----------------------------------------------------------------------------------------
@agent_tool("return_rates", "read", "bo.ops.view", "Return rate per client for ACH over the last 60 days against the 15 percent overall threshold.")
async def return_rates(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    since = (clock.today() - timedelta(days=60)).isoformat()
    thr = D(str(a.get("threshold", 15)))
    rows = (await s.execute(select(Transaction.company_id, func.count(), func.sum(func.iif(Transaction.status == "returned", 1, 0))).where(Transaction.rail.like("ach%"), Transaction.posted_date >= since).group_by(Transaction.company_id))).all()
    names = dict((await s.execute(select(Company.id, Company.name).where(Company.id.in_([r[0] for r in rows])))).all()) if rows else {}
    out = []
    for cid, n, ret in rows:
        rate = (D(int(ret or 0)) * 100 / D(n)).quantize(D("0.01")) if n else D(0)
        out.append({"company_id": cid, "company": names.get(cid), "entries": n, "returned": int(ret or 0), "rate_pct": str(rate), "near": rate >= thr * D("0.6"), "over": rate >= thr})
    out.sort(key=lambda x: -D(x["rate_pct"]))
    near = [x for x in out if x["near"]]
    return ToolResult(f"{len(near)} of {len(out)} clients are at or above 60% of the {thr}% return-rate threshold.", {"threshold": str(thr), "clients": out[:20], "near": near[:20]},
                      [_c("company", x["company_id"], x["company"] or "client", f"/sam/companies/{x['company_id']}") for x in near[:5]])


@handler("AGT-24")
async def return_monitor(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("return_rates", {"threshold": context.get("threshold", 15)})
    for x in r.data["near"][:5]:
        await rc.propose("alert_tuning", f"Alert {x['company']} when ACH returns pass {max(5, int(D(x['rate_pct']) * 2))}%", {"company_id": x["company_id"], "alert_at_pct": max(5, int(D(x["rate_pct"]) * 2))}, 60,
                         [], {"current_rate_pct": x["rate_pct"], "returned": x["returned"], "entries": x["entries"]})
    return Output(r.summary + "".join(f"\n{x['company']}: {x['rate_pct']}% ({x['returned']} of {x['entries']})" for x in r.data["near"][:5]), r.citations, {"rates": r.data, "tools": ["return_rates"]}, [])


@kind("alert_tuning", "bo.config.edit")
async def _accept_tuning(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.sam import config as cfg

    co = await s.get(Company, payload["company_id"])
    ch = await cfg.propose(s, ctx, "alert_tuning", "company", co.id, f"Return-rate alert for {co.name} at {payload['alert_at_pct']}%", {"alert_at_pct": (co.settings_json or {}).get("return_rate_alert_pct")}, {"alert_at_pct": payload["alert_at_pct"]})
    return "config_change", ch.id  # a checker approves it in the normal queue


@applier("alert_tuning")
async def _apply_tuning(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    co = await s.get(Company, ch.object_key)
    val = (ch.before_json if back else ch.after_json).get("alert_at_pct")
    co.settings_json = {**(co.settings_json or {}), "return_rate_alert_pct": val}


# ---- AGT-25 Exam Evidence Pack ---------------------------------------------------------------------------------------------------------
@agent_tool("evidence_pack", "read", "bo.audit.view", "Assemble counts and links for entitlement, SoD, change, file SLA and privileged-access evidence for a period.")
async def evidence_pack(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.ent2 import EntitlementChange, RecertCampaign

    t0, t1 = a.get("from") or (clock.today() - timedelta(days=90)).isoformat(), a.get("to") or clock.today().isoformat()
    from datetime import date as _date, datetime as _dt, time as _t   # the period is in bank time, so its edges are converted to UTC instants before comparing with stored times
    lo = _dt.combine(_date.fromisoformat(t0), _t.min, tzinfo=clock.tz).astimezone(UTC)
    hi = _dt.combine(_date.fromisoformat(t1) + timedelta(days=1), _t.min, tzinfo=clock.tz).astimezone(UTC)

    async def cnt(model, *conds):  # noqa: ANN001, ANN202
        return int(await s.scalar(select(func.count()).select_from(model).where(*conds)) or 0)
    cc = dict((await s.execute(select(ConfigChange.status, func.count()).where(ConfigChange.created_at >= lo, ConfigChange.created_at < hi).group_by(ConfigChange.status))).all())
    sla = dict((await s.execute(select(SlaEvent.state, func.count()).where(SlaEvent.business_date >= t0, SlaEvent.business_date <= t1).group_by(SlaEvent.state))).all())
    camps = (await s.scalars(select(RecertCampaign).where(RecertCampaign.created_at >= lo, RecertCampaign.created_at < hi))).all()
    data = {"period": {"from": t0, "to": t1}, "entitlement_changes": await cnt(EntitlementChange, EntitlementChange.created_at >= lo, EntitlementChange.created_at < hi), "sod_violations_open": await cnt(SodViolation, SodViolation.status == "open"),
            "access_reviews": [{"name": c.name, "audience": c.audience, "status": c.status} for c in camps], "config_changes": cc, "file_sla": sla,
            "break_glass_sessions": await cnt(BreakGlass, BreakGlass.created_at >= lo, BreakGlass.created_at < hi), "unmask_events": await cnt(UnmaskGrant, UnmaskGrant.created_at >= lo, UnmaskGrant.created_at < hi),
            "audit_events": await cnt(AuditEvent, AuditEvent.occurred_at >= lo, AuditEvent.occurred_at < hi)}
    return ToolResult(f"Evidence for {t0} to {t1}: {data['entitlement_changes']} entitlement changes, {sum(cc.values())} configuration changes, {len(camps)} access reviews, {data['break_glass_sessions']} break-glass sessions, {data['unmask_events']} unmask events.", data,
                      [_c("report", "R-ADM-12", "Access review results", "/reports/R-ADM-12"), _c("report", "R-SAM-19", "Unmask log", "/sam/unmask-log")])


@handler("AGT-25")
async def exam_evidence(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("evidence_pack", {"from": context.get("from"), "to": context.get("to")})
    return Output(r.summary, r.citations, {"pack": r.data, "tools": ["evidence_pack"]}, ["Auditor reviews each artefact"])


# ---- AGT-26 Test Data Generator (dev only) ---------------------------------------------------------------------------------------------
@agent_tool("synthesize_file", "read", "bo.dev.simulator", "Build a synthetic file or scenario for UAT. Fake names and numbers only; nothing is written to real data.")
async def synthesize_file(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    import random

    from app.core.config import settings
    if getattr(settings, "env", "dev") not in ("dev", "development", "test", "local"):
        raise AppError("FORBIDDEN", "Test data can only be generated in a development environment.")
    n = max(1, min(int(a.get("rows", 5)), 500))
    rnd = random.Random(int(a.get("seed", 42)))
    kind_ = a.get("layout", "payments_csv")
    names = ["Test Supplies LLC", "Demo Logistics Inc", "Sample Foods Co", "Example Tools Ltd", "Mock Services Corp"]
    if kind_ == "check_issue_csv":
        lines = ["check_number,amount,issue_date,payee"] + [f"{100000 + i},{rnd.randint(100, 90000)}.{rnd.randint(0, 99):02d},{clock.today().isoformat()},{rnd.choice(names)}" for i in range(n)]
    elif kind_ == "payments_csv":
        lines = ["name,account_number,routing_number,amount,currency,value_date"] + [f"{rnd.choice(names)},{rnd.randint(10**8, 10**9 - 1)},021000021,{rnd.randint(100, 90000)}.{rnd.randint(0, 99):02d},USD,{clock.today().isoformat()}" for i in range(n)]
    else:
        raise AppError("VALIDATION_ERROR", "Choose a layout: payments_csv or check_issue_csv.")
    return ToolResult(f"Built a {kind_} file with {n} rows. All names and numbers are made up.", {"layout": kind_, "rows": n, "content": "\n".join(lines) + "\n", "synthetic": True})


@handler("AGT-26")
async def test_data(rc: RunContext, text: str, context: dict) -> Output:
    n = re.search(r"(\d+)\s*(?:rows|payments|checks|records)", text.lower())
    layout = "check_issue_csv" if re.search(r"check", text.lower()) else "payments_csv"
    r = await rc.call("synthesize_file", {"layout": layout, "rows": int(n.group(1)) if n else 5, "seed": context.get("seed", 42)})
    return Output(r.summary, [], {"file": r.data, "tools": ["synthesize_file"]}, ["Download the file"])


# ---- AGT-27 Transaction Code Mapper ----------------------------------------------------------------------------------------------------
RULES = [(r"payroll|salary|wages", "Payroll credit", "142", "PMNT-ICDT-SALA", ["payroll"]), (r"wire|swift|fedwire", "Wire", "195", "PMNT-ICDT-XBCT", ["wires"]), (r"ach (credit|cr)|direct deposit", "ACH credit", "142", "PMNT-RCDT-ESCT", ["ach"]),
         (r"ach (debit|db)|direct debit", "ACH debit", "451", "PMNT-IDDT-ESDD", ["ach"]), (r"check|cheque|chk", "Check", "475", "PMNT-ICHQ-CCHQ", ["checks"]), (r"fee|charge|commission", "Bank fee", "698", "PMNT-MCOP-CHRG", ["fees"]),
         (r"interest", "Interest", "698", "PMNT-MCOP-INTR", ["interest"]), (r"lockbox|deposit", "Deposit", "115", "PMNT-RCDT-CDPT", ["deposits"]), (r"card|pos|atm", "Card", "475", "PMNT-CCRD-POSD", ["cards"])]


@agent_tool("unmapped_codes", "read", "bo.config.edit", "List host transaction codes with no mapping, with sample descriptions, rails and amounts, and propose a mapping from similar codes.")
async def unmapped_codes(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.models.platform import ReferenceCode as RefData

    given = a.get("codes")
    if given:
        rows = [{"code": c["code"], "descriptions": c.get("descriptions", []), "rails": c.get("rails", []), "n": c.get("n", len(c.get("descriptions", []))), "avg": c.get("avg")} for c in given]
    else:
        known = set((await s.scalars(select(RefData.code).where(RefData.kind == "bai2"))).all()) | set((await s.scalars(select(TxnCodeMap.host_code))).all())
        q = (await s.execute(select(Transaction.bai_type_code, func.count()).where(Transaction.bai_type_code.not_in(known) if known else True).group_by(Transaction.bai_type_code).limit(50))).all()
        rows = []
        for code, n in q:
            sample = (await s.scalars(select(Transaction).where(Transaction.bai_type_code == code).limit(5))).all()
            rows.append({"code": code, "descriptions": [t.description for t in sample], "rails": sorted({t.rail for t in sample}), "n": n, "avg": None})
    props = []
    for r in rows:
        blob = " ".join(r["descriptions"] + r["rails"]).lower()
        hit = next(((t, b, i, g) for pat, t, b, i, g in RULES if re.search(pat, blob)), None)
        kinds = {t for pat, t, *_ in RULES if re.search(pat, blob)}
        if hit:
            props.append({"host_code": r["code"], "master_type": hit[0], "bai2_code": hit[1], "iso_code": hit[2], "groups": hit[3], "split_by_context": len(kinds) > 1,
                          "confidence": 85 if len(kinds) == 1 else 55, "why": f"Descriptions mention {', '.join(sorted(kinds))}" + (" - mixed use, consider splitting by context" if len(kinds) > 1 else "")})
        else:
            props.append({"host_code": r["code"], "master_type": None, "why": "Nothing in the samples matches a known type; ask the host team", "confidence": 0})
    return ToolResult(f"{len(rows)} unmapped host code{'s' if len(rows) != 1 else ''}; proposed a mapping for {sum(1 for p in props if p['master_type'])}.", {"proposals": props, "unmapped": len(rows)})


@handler("AGT-27")
async def code_mapper(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("unmapped_codes", {"codes": context.get("codes")})
    for p in r.data["proposals"]:
        if p["master_type"]:
            await rc.propose("txn_code_mapping", f"Map host code {p['host_code']} to {p['master_type']} (BAI2 {p['bai2_code']})", {k: p[k] for k in ("host_code", "master_type", "bai2_code", "iso_code", "groups", "split_by_context")}, p["confidence"], [], {"why": p["why"]})
    lines = [f"{p['host_code']}: {p['master_type'] or 'no suggestion'} - {p['why']}" for p in r.data["proposals"]]
    return Output(r.summary + ("\n" + "\n".join(lines) if lines else ""), [], {"mapping": r.data, "tools": ["unmapped_codes"]}, ["Accept to send each mapping for approval"] if rc.proposals else [])


@kind("txn_code_mapping", "bo.config.edit")
async def _accept_mapping(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.sam import config as cfg

    ch = await cfg.propose(s, ctx, "txn_mapping", "txn_code", payload["host_code"], f"Map host code {payload['host_code']} to {payload['master_type']}", {}, payload)
    return "config_change", ch.id  # high-risk area: two approvers outside the maker's team


@applier("txn_mapping")
async def _apply_mapping(s: AsyncSession, ch: ConfigChange, back: bool) -> None:
    row = await s.scalar(select(TxnCodeMap).where(TxnCodeMap.host_code == ch.object_key))
    b = ch.before_json or {}
    if back:
        if row is None:
            return
        if b.get("master_type"):  # an edit or a retirement: put the old mapping back
            row.master_type, row.bai2_code, row.iso_code, row.groups_json, row.status = b["master_type"], b["bai2_code"], b.get("iso_code"), b.get("groups", []), b.get("status", "active")
        else:
            row.status = "retired"  # it was new: keep the row for history but stop using it
        return
    a = ch.after_json
    if a.get("action") == "retire":
        if row is not None:
            row.status = "retired"
        return
    if row is None:
        s.add(TxnCodeMap(id=uuid7(), host_code=ch.object_key, master_type=a["master_type"], bai2_code=a["bai2_code"], iso_code=a.get("iso_code"), groups_json=a.get("groups", []), split_by_context=bool(a.get("split_by_context"))))
    else:
        row.master_type, row.bai2_code, row.iso_code, row.groups_json, row.status = a["master_type"], a["bai2_code"], a.get("iso_code"), a.get("groups", []), "active"


_ = (CrmCase, User, Counter)
