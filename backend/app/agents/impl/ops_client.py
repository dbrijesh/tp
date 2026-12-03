"""Phase 24, client side: AGT-06 Positive Pay Triage, AGT-07 Payment Repair, AGT-08 Import Mapping, AGT-09 Recipient Change Guard, AGT-10 Reconciliation,
AGT-11 Cash Forecast, AGT-12 Entitlement Advisor (SPEC_ENHANCEMENTS 8.2). Read tools find and score; the only way anything changes is an accepted proposal that runs the normal flow."""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import safety
from app.agents.platform import Output, RunContext, handler, kind
from app.agents.tools import ToolResult, agent_tool
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.models.accounts import Account
from app.models.identity import User
from app.models.ops import CheckIssue, ForecastEntry, PPException, PresentedItem, ReceivableMatch
from app.models.payments import Payee, PayeeAccount, Payment

D = Decimal


def _cite(kind_: str, id_: str, label: str, link: str) -> dict:
    return {"kind": kind_, "id": id_, "label": label, "link": link}


def _sim(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 0
    return int(100 * SequenceMatcher(None, re.sub(r"[^a-z0-9 ]", "", a.lower()), re.sub(r"[^a-z0-9 ]", "", b.lower())).ratio())


# ---- AGT-06 Positive Pay Triage -------------------------------------------------------------------------------------------------------
def _return_reason(kind_: str, reasons: list[str]) -> str:
    """Reasons the bank accepts: ACH needs an R-code, checks use the standard list."""
    if kind_ == "ach":
        return "R10"
    text = " ".join(reasons).lower()
    for needle, reason in (("more than once", "Duplicate presentment"), ("already paid", "Duplicate presentment"), ("differs from the issued amount", "Amount does not match"), ("payee on the image", "Payee does not match"),
                           ("stale", "Stale dated")):
        if needle in text:
            return reason
    return "Refer to maker"


async def _score_exception(s: AsyncSession, ctx: Ctx, e: PPException) -> dict:
    reasons: list[str] = []
    risk = 0
    if e.kind == "check":
        issue = await s.scalar(select(CheckIssue).where(CheckIssue.company_id == e.company_id, CheckIssue.account_id == e.account_id, CheckIssue.check_number == e.check_number))
        if issue is None:
            risk += 3
            reasons.append("No matching check issue on file")
        else:
            if issue.void:
                risk += 3
                reasons.append("The check was voided in your issue file")
            if issue.stale:
                risk += 2
                reasons.append("The check is stale-dated")
            if issue.status == "paid":
                risk += 3
                reasons.append("This check number was already paid")
            if e.issued_amount is not None and e.amount != e.issued_amount:
                risk += 3
                reasons.append(f"Amount presented {e.amount:,.2f} differs from the issued amount {e.issued_amount:,.2f}")
        sim = _sim(e.payee_name, e.issued_payee_name or (issue.payee_name if issue else None))
        if e.payee_name and (e.issued_payee_name or issue) and sim < 70:
            risk += 2
            reasons.append(f"Payee on the image looks different from the issued payee (similarity {sim}%)")
        dup = await s.scalar(select(func.count()).select_from(PresentedItem).where(PresentedItem.company_id == e.company_id, PresentedItem.account_id == e.account_id, PresentedItem.check_number == e.check_number))
        if (dup or 0) > 1:
            risk += 3
            reasons.append("The same check number was presented more than once")
        if not reasons:
            reasons.append("Matches the issue file on amount, payee and check number")
    else:
        paid = await s.scalar(select(func.count()).select_from(PPException).where(PPException.company_id == e.company_id, PPException.kind == "ach", PPException.originator_company_id == e.originator_company_id,
                                                                                  PPException.status == "paid", PPException.id != e.id)) or 0
        ret = await s.scalar(select(func.count()).select_from(PPException).where(PPException.company_id == e.company_id, PPException.kind == "ach", PPException.originator_company_id == e.originator_company_id,
                                                                                 PPException.status == "returned", PPException.id != e.id)) or 0
        if paid == 0 and ret == 0:
            risk += 3
            reasons.append("First time this originator has debited the account")
        elif ret > paid:
            risk += 2
            reasons.append(f"You returned this originator {ret} time{'s' if ret != 1 else ''} before")
        else:
            reasons.append(f"You paid this originator {paid} time{'s' if paid != 1 else ''} before")
    decision = "return" if risk >= 3 else "pay"
    conf = min(95, 55 + 10 * (risk if decision == "return" else 3)) if decision == "return" else max(60, 90 - 10 * risk)
    return {"id": e.id, "kind": e.kind, "check_number": e.check_number, "originator": e.originator_name, "amount": format(e.amount, "f"), "payee": e.payee_name, "decision": decision,
            "confidence": int(conf), "reasons": reasons, "return_reason": _return_reason(e.kind, reasons) if decision == "return" else None}


@agent_tool("pospay_review", "read", "fraud.arps.view", "Compare each open positive pay exception with the issue file, presented data, payee similarity, history and duplicates, and suggest Pay or Return.")
async def pospay_review(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    rows = (await s.scalars(select(PPException).where(PPException.company_id.in_(ctx.company_ids), PPException.status == "open").order_by(PPException.amount.desc()).limit(min(int(a.get("limit", 100)), 200)))).all()
    items = [await _score_exception(s, ctx, e) for e in rows if ctx.ent is not None]
    n_pay = sum(1 for i in items if i["decision"] == "pay")
    return ToolResult(f"{len(items)} open exceptions: suggest paying {n_pay} and returning {len(items) - n_pay}.", {"items": items, "pay": n_pay, "return": len(items) - n_pay},
                      [_cite("pospay", i["id"], f"Exception {i['check_number'] or i['originator'] or i['id'][:8]}", "/positive-pay") for i in items[:6]])


@handler("AGT-06")
async def pospay_triage(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("pospay_review", {})
    items = r.data.get("items", [])
    if not items:
        return Output("No positive pay exceptions are waiting for a decision.", [], {"items": [], "tools": ["pospay_review"]})
    await rc.propose("pospay_decision", f"Pay {r.data['pay']} and return {r.data['return']} exceptions", {"items": [{"id": i["id"], "decision": i["decision"], "reason": i["return_reason"]} for i in items]},
                     int(sum(i["confidence"] for i in items) / len(items)), [{"kind": "pospay", "id": i["id"], "label": "; ".join(i["reasons"])[:120], "link": "/positive-pay"} for i in items[:8]],
                     {"suggestions": [{"id": i["id"], "decision": i["decision"], "confidence": i["confidence"], "reasons": i["reasons"]} for i in items]})
    lines = [f"{r.summary} Review the reasons, change any you disagree with, then accept to decide them all at once. Nothing is decided until you accept."]
    return Output("\n".join(lines), r.citations, {"items": items, "tools": ["pospay_review"]}, ["Accept suggestions", "Change an item first"])


@kind("pospay_decision", "pospay.decision", editable=("items",))
async def _accept_pospay(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.core.deps import get_scoped
    from app.domain.pospay import service as svc

    done = failed = 0
    for it in payload["items"]:
        try:
            async with s.begin_nested():
                e = await get_scoped(s, ctx, PPException, it["id"])
                ctx.need("pospay.decision" if e.kind == "check" else "achfilter.decision", e.account_id)
                await svc.decide(s, ctx, e, it["decision"], it.get("reason"))
                done += 1
        except AppError:
            failed += 1
    p.diff_json = {**p.diff_json, "decided": done, "failed": failed}
    return "pp_decisions", p.id


# ---- AGT-07 Payment Repair -----------------------------------------------------------------------------------------------------------------
@agent_tool("payment_failure", "read", "payments.view", "Explain why a payment was returned, rejected or changed (return code, reject code, notification of change) in plain words.")
async def payment_failure(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.seed.ref_data import ACH_RETURNS, NOC_CODES

    ref = (a.get("reference") or "").upper()
    p = await s.scalar(select(Payment).where(Payment.company_id.in_(ctx.company_ids), (Payment.reference == ref) | (Payment.id == a.get("payment_id"))))
    if p is None:
        return ToolResult("I could not find that payment. Give its reference, for example PAY-2026-000123.", {"found": False})
    noc = (p.behaviour_json or {}).get("noc")
    data = {"found": True, "payment_id": p.id, "reference": p.reference, "status": p.status, "rail": p.rail, "amount": format(p.amount, "f"), "currency": p.currency, "return_code": p.return_code,
            "reject_code": p.reject_code, "noc": noc, "status_reason": p.status_reason}
    cite = [_cite("payment", p.id, p.reference, f"/payments/{p.id}")]
    if noc:
        desc = NOC_CODES.get(noc["code"], noc["code"])
        return ToolResult(f"The receiving bank sent a change notice {noc['code']}: {desc}. {'You already applied it.' if noc.get('applied') else 'Update the recipient details so future payments go through.'}",
                          {**data, "fix": "apply_noc", "noc_applied": bool(noc.get("applied"))}, cite)
    if p.return_code:
        desc = ACH_RETURNS.get(p.return_code, p.return_code)
        fix = {"R01": "Fund the account, then send the payment again as a new draft.", "R02": "Ask the recipient for new bank details; the account is closed.", "R03": "Check the account and routing numbers with the recipient.",
               "R04": "Check the account number format with the recipient.", "R10": "The recipient says they did not authorise this. Do not resend; contact them first."}.get(p.return_code, "Check the reason with the recipient before sending again.")
        return ToolResult(f"The payment was returned with code {p.return_code}: {desc}. {fix}", {**data, "fix": "copy" if p.return_code in ("R01", "R09") else "contact", "advice": fix}, cite)
    if p.reject_code or p.format_error_json:
        err = (p.format_error_json or {}).get("message") or p.status_reason or p.reject_code
        return ToolResult(f"The payment was rejected: {err}. Fix the field named in the message and send it again as a new draft.", {**data, "fix": "copy", "error": err}, cite)
    return ToolResult(f"This payment is {p.status.lower().replace('_', ' ')}. I found no return, reject or change notice on it.", {**data, "fix": None}, cite)


@handler("AGT-07")
async def payment_repair(rc: RunContext, text: str, context: dict) -> Output:
    ref = re.search(r"pay-\d{4}-\d{4,8}", text.lower())
    r = await rc.call("payment_failure", {"reference": (ref.group(0) if ref else context.get("reference")), "payment_id": context.get("payment_id")})
    fix = r.data.get("fix")
    if fix == "apply_noc" and not r.data.get("noc_applied"):
        await rc.propose("payment_fix", f"Apply the change notice to the recipient of {r.data['reference']}", {"action": "apply_noc", "payment_id": r.data["payment_id"]}, 85, r.citations,
                         {"corrected": r.data["noc"]["corrected"]})
    elif fix == "copy":
        await rc.propose("payment_fix", f"Create a new draft copy of {r.data['reference']} to fix and resend", {"action": "copy", "payment_id": r.data["payment_id"]}, 70, r.citations, {"why": r.data.get("advice") or r.data.get("error")})
    return Output(r.summary, r.citations, {"failure": r.data, "tools": ["payment_failure"]}, ["Accept the proposal to prepare the fix"] if rc.proposals else [])


@kind("payment_fix", "payments.view", editable=("remittance_text", "value_date"))
async def _accept_fix(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.domain.payees import service as payee_svc
    from app.domain.payments import service as pay

    pm = await s.scalar(select(Payment).where(Payment.id == payload["payment_id"], Payment.company_id.in_(ctx.company_ids)))
    if pm is None:
        raise AppError("NOT_FOUND", "Payment not found.")
    if payload["action"] == "apply_noc":
        if not ctx.has("payees.edit"):
            raise AppError("FORBIDDEN", "You need the right to edit recipients to apply a change notice.")
        noc = (pm.behaviour_json or {}).get("noc")
        if not noc or noc.get("applied") or not pm.payee_id:
            raise AppError("INVALID_TRANSITION", "There is no unapplied change notice for a saved recipient on this payment.")
        payee = await s.get(Payee, pm.payee_id)
        acct = await s.get(PayeeAccount, pm.payee_account_id) if pm.payee_account_id else None
        corr = dict(noc["corrected"])
        changes: dict = {}
        if corr.get("name"):
            changes["name"] = corr.pop("name")
        if corr and acct:
            changes["accounts"] = [{"id": acct.id, **corr}]
        await payee_svc.request_edit(s, ctx, payee, changes)  # goes to the normal recipient approval and cool-off
        pm.behaviour_json = {**(pm.behaviour_json or {}), "noc": {**noc, "applied": True}}
        return "payee", payee.id
    new, _warns = await pay.copy(s, ctx, pm)
    for k in ("remittance_text", "value_date"):
        if payload.get(k):
            setattr(new, k, payload[k])
    return "payment", new.id


# ---- AGT-08 Import Mapping -----------------------------------------------------------------------------------------------------------------
@agent_tool("infer_layout", "read", "payments.import", "Infer delimiter, header, column mapping and date and amount formats from a pasted sample of an import file.")
async def infer_layout(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.domain.payments import imports
    from app.domain.payments.profiles2 import TYPES, read_rows

    sample = a.get("sample") or ""
    if len(sample.strip().splitlines()) < 2:
        return ToolResult("Paste at least a header line and one data line.", {"ok": False})
    ptype = a.get("profile_type") or "wire_standard"
    if ptype not in TYPES:
        raise AppError("VALIDATION_ERROR", f"Profile type must be one of {', '.join(TYPES)}.")
    try:
        delim = csv.Sniffer().sniff(sample[:4000], delimiters=",;|\t").delimiter
    except csv.Error:
        delim = ","
    st = {"delimiter": delim, "qualifier": '"', "header_rows": 1, "trailer_rows": 0, "encoding": "utf-8-sig", "widths": []}
    header, rows = read_rows(sample.encode(), "delimited", st)
    if not rows:
        return ToolResult("I could not read any data rows below the header.", {"ok": False})
    sug = imports.auto_mapping(header)
    fields = TYPES[ptype]["fields"]
    mapping = {f: {"column": sug[f]} for f, _r in fields if f in sug and sug[f] in header}
    cells = [r[1] for r in rows[:5]]
    joined = " ".join(c for row in cells for c in row)
    dfmt = "YYYY-MM-DD" if re.search(r"\b\d{4}-\d{2}-\d{2}\b", joined) else "MM/DD/YYYY" if re.search(r"\b\d{2}/\d{2}/\d{4}\b", joined) else None
    comma_decimal = bool(re.search(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", joined))
    missing = [f for f, req in fields if req and f not in mapping]
    settings = {"delimiter": delim, "qualifier": '"', "header_rows": 1, "trailer_rows": 0, "encoding": "utf-8-sig", **({"date_format": dfmt} if dfmt else {})}
    ok = not missing
    return ToolResult(f"I read {len(rows)} sample rows with the '{delim}' separator and matched {len(mapping)} of {len(fields)} fields." + (f" Still to map: {', '.join(missing)}." if missing else " Every required field is mapped."),
                      {"ok": ok, "delimiter": delim, "header": header, "mapping": mapping, "settings": settings, "profile_type": ptype, "missing": missing, "date_format": dfmt, "comma_decimal": comma_decimal, "rows": len(rows)})


@handler("AGT-08")
async def import_mapping(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("infer_layout", {"sample": context.get("sample", ""), "profile_type": context.get("profile_type", "wire_standard")})
    d = r.data
    if d.get("ok") is not True:
        return Output(r.summary, [], {"inferred": d, "tools": ["infer_layout"]}, ["Map the missing fields by hand"] if d.get("missing") else [])
    name = (context.get("name") or "Imported layout")[:80]
    await rc.propose("import_profile", f"Import profile '{name}' ({d['profile_type'].replace('_', ' ')})", {"kind": "import", "profile_type": d["profile_type"], "name": name, "format": "delimited", "settings": d["settings"],
                                                                                                        "mapping": d["mapping"], "visibility": "private", "validation_mode": "partial"}, 80, [], {"columns": d["header"], "mapping": d["mapping"]})
    return Output(r.summary + " Accept to save it as your private import profile, then use it to preview the file.", [], {"inferred": d, "tools": ["infer_layout"]}, ["Accept to save the profile"])


@kind("import_profile", "payments.import", editable=("name", "visibility", "validation_mode"))
async def _accept_profile(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.domain.payments.profiles2 import ProfileIn, create_profile

    res = await create_profile(ProfileIn(**payload), ctx, s)
    return "profile", res["id"]


# ---- AGT-09 Recipient Change Guard -----------------------------------------------------------------------------------------------------
@agent_tool("payee_change_review", "read", "payees.view", "Compare a recipient's changed or pending bank details with history and look for business email compromise patterns.")
async def payee_change_review(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    q = select(Payee).where(Payee.company_id.in_(ctx.company_ids), Payee.status != "deleted")
    p = await s.get(Payee, a["payee_id"]) if a.get("payee_id") else await s.scalar(q.where(Payee.name.ilike(f"%{(a.get('name') or '').strip()}%")).limit(1))
    if p is None or p.company_id not in ctx.company_ids:
        return ToolResult("I could not find that recipient.", {"found": False})
    now = clock.now()
    signals: list[str] = []
    accts = (await s.scalars(select(PayeeAccount).where(PayeeAccount.payee_id == p.id))).all()
    pend = p.pending_change_json or {}
    if pend:
        signals.append("There is a bank detail change waiting for approval")
    if p.cool_off_until and p.cool_off_until > now:
        signals.append("The recipient is still in the cool-off period after a change")
    if any(x.bank_country != p.country for x in accts):
        signals.append(f"The bank country differs from the recipient country ({p.country})")
    if not (p.verification_json or {}):
        signals.append("The recipient's account has not been verified")
    n_paid = await s.scalar(select(func.count()).select_from(Payment).where(Payment.payee_id == p.id, Payment.status.in_(["COMPLETED", "TRANSMITTED", "ACKNOWLEDGED"]))) or 0
    avg = await s.scalar(select(func.avg(Payment.amount)).where(Payment.payee_id == p.id, Payment.status.in_(["COMPLETED", "TRANSMITTED", "ACKNOWLEDGED"])))
    big = await s.scalar(select(func.max(Payment.amount)).where(Payment.payee_id == p.id, Payment.status.in_(["PENDING_APPROVAL", "APPROVED", "DRAFT"])))
    if avg and big and big > D(str(avg)) * 3:
        signals.append(f"A pending payment of {big:,.2f} is much larger than the usual {D(str(avg)):,.2f}")
    if n_paid == 0:
        signals.append("You have never paid this recipient before")
    if p.last_paid_at and (now - p.last_paid_at).days > 180:
        signals.append(f"Last paid {(now - p.last_paid_at).days} days ago, then the details changed")
    risky = len([x for x in signals if "never paid" not in x]) >= 2 or bool(pend and any("cool-off" in x or "country" in x for x in signals))
    rec = "Call the recipient back on a number you already had, not one from the change request, before approving." if risky else "No strong warning signs. Normal approval is enough."
    return ToolResult(f"{len(signals)} warning sign{'s' if len(signals) != 1 else ''} for {p.name}. {rec}", {"found": True, "payee_id": p.id, "name": p.name, "signals": signals, "call_back": risky, "recommendation": rec,
                                                                                                           "payments_made": n_paid}, [_cite("payee", p.id, p.name, f"/recipients/{p.id}")])


@handler("AGT-09")
async def recipient_guard(rc: RunContext, text: str, context: dict) -> Output:
    name = context.get("name") or re.sub(r"^(check|review|is|look at|guard)\s+", "", text.strip(), flags=re.I)[:60]
    r = await rc.call("payee_change_review", {"payee_id": context.get("payee_id"), "name": name})
    body = r.summary + ("\n" + "\n".join(f"- {x}" for x in r.data.get("signals", [])) if r.data.get("signals") else "")
    return Output(body, r.citations, {"review": r.data, "tools": ["payee_change_review"]}, ["Call back before approving"] if r.data.get("call_back") else [])


# ---- AGT-10 Reconciliation ---------------------------------------------------------------------------------------------------------------
@agent_tool("recon_suggestions", "read", "receivables.view", "List suggested invoice matches with confidence and the status of all matches.")
async def recon_suggestions(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    sugg = (await s.scalars(select(ReceivableMatch).where(ReceivableMatch.company_id.in_(ctx.company_ids), ReceivableMatch.status == "suggested").order_by(ReceivableMatch.confidence.desc()).limit(200))).all()
    by_status = dict((await s.execute(select(ReceivableMatch.status, func.count()).where(ReceivableMatch.company_id.in_(ctx.company_ids)).group_by(ReceivableMatch.status))).all())
    floor = int(a.get("min_confidence", 80))
    strong = [m for m in sugg if m.confidence >= floor]
    return ToolResult(f"{len(sugg)} suggested matches, {len(strong)} at {floor}% confidence or higher.", {"suggested": len(sugg), "strong": len(strong), "min_confidence": floor, "by_status": by_status,
                                                                                                          "ids": [m.id for m in strong], "weak": [{"id": m.id, "confidence": m.confidence} for m in sugg if m.confidence < floor][:20]})


@handler("AGT-10")
async def reconciliation(rc: RunContext, text: str, context: dict) -> Output:
    r = await rc.call("recon_suggestions", {"min_confidence": context.get("min_confidence", 80)})
    d = r.data
    if d["strong"]:
        await rc.propose("recon_match", f"Confirm {d['strong']} invoice matches", {"ids": d["ids"]}, d["min_confidence"], [], {"matches": d["strong"], "left_for_review": d["suggested"] - d["strong"]})
    weak = d["suggested"] - d["strong"]
    extra = f" {weak} lower-confidence match{'es' if weak != 1 else ''} need your eyes." if weak else ""
    return Output(r.summary + extra, [], {"recon": d, "tools": ["recon_suggestions"]}, ["Confirm the strong matches"] if d["strong"] else [])


@kind("recon_match", "receivables.view")
async def _accept_recon(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    rows = (await s.scalars(select(ReceivableMatch).where(ReceivableMatch.id.in_(payload["ids"]), ReceivableMatch.company_id.in_(ctx.company_ids), ReceivableMatch.status == "suggested"))).all()
    for m in rows:
        m.status, m.method = "confirmed", "manual"
    p.diff_json = {**p.diff_json, "confirmed": len(rows)}
    return "recon_batch", p.id


# ---- AGT-11 Cash Forecast ----------------------------------------------------------------------------------------------------------------
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "fourteen": 14}


@agent_tool("forecast_whatif", "read", "liquidity.view", "Shift or scale forecast entries in memory and compare the lowest projected cash with and without the change. Nothing is saved.")
async def forecast_whatif(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    today = clock.today()
    horizon = int(a.get("days", 45))
    end = (today + timedelta(days=horizon)).isoformat()
    ents = (await s.scalars(select(ForecastEntry).where(ForecastEntry.company_id.in_(ctx.company_ids), ForecastEntry.date >= today.isoformat(), ForecastEntry.date <= end))).all()
    if not ents:
        return ToolResult("There are no forecast entries in the next " + str(horizon) + " days.", {"entries": 0})
    word = (a.get("match") or "").lower()
    hit = [e for e in ents if word and (word in (e.description or "").lower() or word in e.category.lower())]
    shift, pct = int(a.get("shift_days", 0)), D(str(a.get("pct", 0)))

    def curve(adj: bool) -> dict[str, D]:
        net: dict[str, D] = defaultdict(lambda: D(0))
        for e in ents:
            d, amt = e.date, e.amount
            if adj and e in hit:
                d = (clock.today().__class__.fromisoformat(e.date) + timedelta(days=shift)).isoformat()
                amt = e.amount * (1 + pct / 100)
            net[d] += amt
        out, run = {}, D(0)
        for d in sorted(net):
            run += net[d]
            out[d] = run
        return out

    base, alt = curve(False), curve(True)
    lb, la = min(base.items(), key=lambda x: x[1]), min(alt.items(), key=lambda x: x[1])
    return ToolResult(f"{len(hit)} entr{'ies' if len(hit) != 1 else 'y'} changed. Lowest projected net cash moves from {lb[1]:,.2f} on {lb[0]} to {la[1]:,.2f} on {la[0]}.",
                      {"entries": len(ents), "changed": len(hit), "lowest_before": format(lb[1], "f"), "lowest_before_date": lb[0], "lowest_after": format(la[1], "f"), "lowest_after_date": la[0],
                       "change_in_low": format(la[1] - lb[1], "f"), "shift_days": shift, "pct": str(pct), "matched": [e.description or e.category for e in hit][:5]})


@handler("AGT-11")
async def cash_forecast(rc: RunContext, text: str, context: dict) -> Output:
    low = text.lower()
    n = re.search(r"(\d+|" + "|".join(NUMBER_WORDS) + r")\s*(day|week|month)s?", low)
    shift = 0
    if n and re.search(r"delay|push|defer|postpone|move.*later", low):
        k = int(n.group(1)) if n.group(1).isdigit() else NUMBER_WORDS[n.group(1)]
        shift = k * {"day": 1, "week": 7, "month": 30}[n.group(2)]
    elif n and re.search(r"bring forward|earlier|accelerate|pull", low):
        k = int(n.group(1)) if n.group(1).isdigit() else NUMBER_WORDS[n.group(1)]
        shift = -k * {"day": 1, "week": 7, "month": 30}[n.group(2)]
    pct = re.search(r"(\d+)\s*%", low)
    sign = -1 if re.search(r"reduce|cut|lower|decrease", low) else 1
    stop = {"the", "a", "an", "my", "our", "payment", "payments", "receipt", "by", "if", "what", "we", "delay", "push", "defer", "bring", "forward", "increase", "reduce", "cut", "weeks", "week", "days", "day", "two", "one", "three"}
    m = re.search(r"(?:the|our|my)\s+([A-Za-z][\w&-]*)\s+(?:payment|receipt|invoice|payroll|entry)", text) or re.search(r"\b(payroll|rent|tax|vendor|loan|interest)\b", low)
    match = (m.group(1) if m else next((w for w in re.findall(r"[A-Z][a-z]+", text) if w.lower() not in stop), "")) or ""
    r = await rc.call("forecast_whatif", {"match": match, "shift_days": shift, "pct": sign * int(pct.group(1)) if pct else 0})
    return Output(r.summary + (" This is a what-if only: your forecast was not changed." if r.data.get("changed") is not None else ""), [], {"whatif": r.data, "tools": ["forecast_whatif"]}, ["Try another scenario"])


# ---- AGT-12 Entitlement Advisor ----------------------------------------------------------------------------------------------------------
async def _find_user(s: AsyncSession, ctx: Ctx, name: str) -> User | None:
    n = name.strip().lower()
    users = (await s.scalars(select(User).where(User.company_id.in_(ctx.company_ids), User.status != "deleted"))).all()
    return next((u for u in users if u.display_name.lower() == n or u.display_name.lower().startswith(n + " ") or u.login_id.lower() == n), None)


@agent_tool("entitlement_plan", "read", "admin.entitlements.edit", "Work out the grants that make one user like another, minus excluded areas and with limits, and simulate the result.")
async def entitlement_plan(s: AsyncSession, ctx: Ctx, a: dict) -> ToolResult:
    from app.entitlements import admin as eadm
    from app.entitlements import engine
    from app.entitlements import service as ents

    tgt, src = await _find_user(s, ctx, a["target"]), await _find_user(s, ctx, a["like"])
    if tgt is None or src is None:
        who = a["target"] if tgt is None else a["like"]
        return ToolResult(f"I could not find a user called '{who}' in your company.", {"ok": False})
    se, te = await ents.load(s, src), await ents.load(s, tgt)
    skip = tuple(a.get("exclude") or [])
    items, limited = [], 0
    for code in sorted(engine.permission_tree()):
        meta = engine.permission_tree()[code]
        if not meta.grantable or code.startswith(skip) or not se.has(code) or te.has(code):
            continue
        g: dict = {"permission_code": code, "effect": "allow", "subject_type": "user", "subject_id": tgt.id, "reason": f"Same as {src.display_name}"}
        if a.get("ach_limit") and code.startswith("payments.ach") and code.endswith(".initiate"):
            g["conditions"] = {"per_item": str(a["ach_limit"])}
            limited += 1
        items.append({"op": "add_grant", "grant": g})
    for pref in skip:
        for code in sorted(engine.permission_tree()):
            if code.startswith(pref) and te.has(code):
                items.append({"op": "add_grant", "grant": {"permission_code": code, "effect": "deny", "subject_type": "user", "subject_id": tgt.id, "reason": f"Not for {tgt.display_name}"}})
    sim = await eadm.simulate(s, tgt, items)
    return ToolResult(f"{len(items)} changes to make {tgt.display_name} like {src.display_name}" + (f", without {', '.join(skip)}" if skip else "") + (f", with a {a['ach_limit']} per-payment ACH limit on {limited} rights" if limited else "") +
                      f". Simulation: {len(sim.get('gains', []))} rights gained, {len(sim.get('sod', []))} separation-of-duties finding(s).",
                      {"ok": True, "target_id": tgt.id, "target": tgt.display_name, "source": src.display_name, "items": items, "gains": len(sim.get("gains", [])), "sod": sim.get("sod", []), "summary": sim.get("summary")},
                      [_cite("user", tgt.id, tgt.display_name, f"/admin/users/{tgt.id}")])


@handler("AGT-12")
async def entitlement_advisor(rc: RunContext, text: str, context: dict) -> Output:
    m = re.search(r"(?:set up|setup|make|give)\s+(\w+)\s+(?:like|same as|as)\s+(\w+)(.*)", text, re.I)
    if not m:
        return Output("Tell me who and who they should be like, for example: Set up Ravi like Priya but no wires, $50k ACH limit.", [], {})
    tail = m.group(3).lower()
    exclude = (["payments.wire"] if re.search(r"no wires?|without wires?", tail) else []) + (["payments.ach"] if re.search(r"no ach\b|without ach\b", tail) else [])
    lim = re.search(r"\$?\s*(\d[\d,]*)\s*(k|m)?\s*(?:ach\s*)?limit", tail)
    ach_limit = None
    if lim:
        v = D(lim.group(1).replace(",", "")) * {"k": 1000, "m": 1000000}.get((lim.group(2) or "").lower(), 1)
        ach_limit = format(v, "f")
    r = await rc.call("entitlement_plan", {"target": m.group(1), "like": m.group(2), "exclude": exclude, "ach_limit": ach_limit})
    if not r.data.get("ok"):
        return Output(r.summary, [], {"tools": ["entitlement_plan"]})
    d = r.data
    if d["items"]:
        await rc.propose("entitlement_change", f"Make {d['target']} like {d['source']}" + (" (no wires)" if exclude else ""), {"target_user_id": d["target_id"], "items": d["items"], "summary": f"Make {d['target']} like {d['source']}"},
                         85, r.citations, {"gains": d["gains"], "sod": [x.get("rule") for x in d["sod"]]})
    return Output(r.summary + " Accept to put this in a change basket. A second administrator still has to approve it.", r.citations, {"plan": {k: d[k] for k in ("target", "source", "gains", "sod", "summary")}, "tools": ["entitlement_plan"]},
                  ["Accept to create the change basket"])


@kind("entitlement_change", "admin.entitlements.edit")
async def _accept_ent(s: AsyncSession, ctx: Ctx, p, payload: dict) -> tuple[str, str]:  # noqa: ANN001
    from app.entitlements import admin as eadm

    tgt = await s.get(User, payload["target_user_id"])
    if tgt is None or tgt.company_id not in ctx.company_ids:
        raise AppError("NOT_FOUND", "User not found.")
    ch = await eadm.create_change(s, ctx, tgt, payload["items"], payload.get("summary"))
    if not [c for c in ch.sod_json if c["severity"] == "block"]:
        await eadm.submit_change(s, ctx, ch)  # goes to a second administrator
    return "entitlement_change", ch.id


_ = (Account, safety)
