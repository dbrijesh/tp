"""Positive pay (PP-01..09), ACH filters, stop payments, controlled disbursement (CHK-01..05)."""
from __future__ import annotations

import re

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.calendars import calendars
from app.core.clock import clock
from app.core.deps import Ctx
from app.core.errors import AppError
from app.core.events import bus
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.accounts import Account, AccountBalance, Transaction
from app.models.identity import Company
from app.models.ops import AchFilterRule, CheckIssue, PPException, PresentedItem, StopPayment
from app.simulators import core_banking

REASON_TEXT = {"AMOUNT_MISMATCH": "The presented amount does not match the issued amount.", "PAYEE_MISMATCH": "The payee name on the check does not match the issue file.",
               "NO_ISSUE": "No issue record exists for this check number.", "DUPLICATE": "This check number was already paid.", "STALE": "The check is stale-dated.",
               "VOID": "This check was voided.", "REVERSE_REVIEW": "Reverse positive pay: every presented item is reviewed.", "UNAUTHORISED_ORIGINATOR": "The originator is not on the authorised list.",
               "OVER_MAX_AMOUNT": "The amount is above the authorised maximum for this originator.", "SEC_NOT_ALLOWED": "The ACH entry class is not allowed for this originator.",
               "EXPIRED_AUTH": "The originator's authorisation has expired.", "POSTED_REVIEW": "The bank already posted this ACH debit. Accept it, or return it before the cut-off."}
PAYEE_THRESHOLD = 88


def decision_cutoff(company: Company | None, on: date | None = None) -> datetime:
    """Decision cut-off (default 14:00 bank time, NOTE-13 overrides SPEC PP-04) on the given business date, as an aware datetime."""
    hh, mm = (int(x) for x in ((company.settings_json or {}).get("pospay_cutoff", "14:00") if company else "14:00").split(":"))
    d = on or clock.today()
    return datetime.combine(d, time(hh, mm), tzinfo=clock.tz)


async def stale_days(s: AsyncSession, company_id: str) -> int:
    c = await s.get(Company, company_id)
    return int((c.settings_json or {}).get("stale_check_days", 180)) if c else 180


# ---- matching (PP-02) ------------------------------------------------------------------------------------------------
async def match(s: AsyncSession, acct: Account, check_number: str, amount: Decimal, payee: str | None) -> tuple[CheckIssue | None, list[str]]:
    reasons: list[str] = []
    issue = await s.scalar(select(CheckIssue).where(CheckIssue.account_id == acct.id, CheckIssue.check_number == check_number).order_by(CheckIssue.created_at.desc()).limit(1))
    if issue is None:
        return None, ["NO_ISSUE"]
    if issue.void:
        reasons.append("VOID")
    if issue.status == "paid":
        reasons.append("DUPLICATE")
    if issue.stale or (date.fromisoformat(issue.issue_date) < clock.today() - timedelta(days=await stale_days(s, acct.company_id))):
        reasons.append("STALE")
    if issue.amount != amount:
        reasons.append("AMOUNT_MISMATCH")
    if "payee_positive_pay" in (acct.services_json or []) and issue.payee_name and payee and fuzz.token_set_ratio(issue.payee_name.lower(), payee.lower()) < PAYEE_THRESHOLD:
        reasons.append("PAYEE_MISMATCH")
    return issue, reasons


async def stop_hit(s: AsyncSession, acct_id: str, check_number: str, amount: Decimal) -> StopPayment | None:
    try:
        n = int(check_number)
    except ValueError:
        return None
    for sp in (await s.scalars(select(StopPayment).where(StopPayment.account_id == acct_id, StopPayment.status == "active"))).all():
        lo, hi = int(sp.check_from), int(sp.check_to or sp.check_from)
        if lo <= n <= hi and (sp.amount is None or sp.amount == amount):
            return sp
    return None


async def present(s: AsyncSession, acct: Account, check_number: str, amount: Decimal, payee: str | None, channel: str = "clearing", presentment: int = 1,
                  presented_date: date | None = None, force_exception: list[str] | None = None) -> dict:
    """A check arrives from clearing (or a teller): paid when it matches, otherwise an exception for the client (or a stop-payment return)."""
    day = presented_date or clock.today()
    item = PresentedItem(id=uuid7(), company_id=acct.company_id, account_id=acct.id, check_number=check_number, amount=amount, presented_date=day.isoformat(), presentment=presentment,
                         payee_name_ocr=payee, image_front_key=f"chk-{check_number}", image_back_key=f"chkb-{check_number}", channel=channel)
    s.add(item)
    await s.flush()
    sp = await stop_hit(s, acct.id, check_number, amount)
    if sp is not None:
        item.match_status = "stop_hit"
        t = await core_banking.post(s, account_id=acct.id, dc="D", amount=amount, rail="check_paid", bai_code="475", description=f"CHECK #{check_number} RETURNED - STOP PAYMENT", status="rejected",
                                    check_number=check_number, check_paid_date=day.isoformat(), stop_hit=True, counterparty_name=payee, pp_status=None, image_front_key=item.image_front_key,
                                    image_back_key=item.image_back_key, category="Vendor payment", posted_date=day, notify=False)
        await alerts.emit(s, "txn.check_cleared", acct.company_id, title=f"Check {check_number} hit a stop payment and was returned", body=f"{amount:,.2f} presented on {acct.nickname}", dedupe_key=f"stop:{item.id}")
        return {"item": item, "result": "stop_hit", "transaction_id": t.id}
    issue, reasons = await match(s, acct, check_number, amount, payee)
    reverse = "reverse_positive_pay" in (acct.services_json or [])
    if force_exception:
        reasons = list(dict.fromkeys(reasons + force_exception))
    if reverse and not reasons:
        reasons = ["REVERSE_REVIEW"]
    elif reverse and reasons:
        reasons = ["REVERSE_REVIEW", *reasons]
    positive_pay = "positive_pay" in (acct.services_json or []) or reverse
    if reasons and positive_pay:
        company = await s.get(Company, acct.company_id)
        exc = PPException(id=uuid7(), company_id=acct.company_id, account_id=acct.id, kind="check", presented_item_id=item.id, check_number=check_number, amount=amount,
                          issued_amount=issue.amount if issue else None, payee_name=payee, issued_payee_name=issue.payee_name if issue else None, reason_codes=reasons, status="open",
                          decision_cutoff_at=decision_cutoff(company, day), exception_date=day.isoformat(), image_front_key=item.image_front_key, image_back_key=item.image_back_key)
        s.add(exc)
        item.match_status = "exception"
        item.check_issue_id = issue.id if issue else None
        await s.flush()
        bus.publish("positive_pay.exception_created", {"company_id": acct.company_id, "exception_id": exc.id, "account_id": acct.id, "amount": str(amount), "reasons": reasons})
        return {"item": item, "result": "exception", "exception": exc}
    t = await pay_item(s, acct, item, issue, amount, payee, "matched")
    return {"item": item, "result": "paid", "transaction_id": t.id}


async def pay_item(s: AsyncSession, acct: Account, item: PresentedItem, issue: CheckIssue | None, amount: Decimal, payee: str | None, pp_status: str, posted_date: date | None = None) -> Transaction:
    day = posted_date or clock.today()
    bai = "477" if acct.cda_flag and item.presentment else "475"
    t = await core_banking.post(s, account_id=acct.id, dc="D", amount=amount, rail="check_paid", bai_code=bai, description=f"CHECK PAID #{item.check_number}", check_number=item.check_number,
                                check_issue_date=issue.issue_date if issue else None, check_paid_date=day.isoformat(), counterparty_name=payee or (issue.payee_name if issue else None),
                                image_front_key=item.image_front_key, image_back_key=item.image_back_key, pp_status=pp_status, category="Vendor payment", posted_date=day)
    item.match_status = "paid"
    if issue is not None:
        issue.status, issue.paid_date = "paid", day.isoformat()
    if acct.cda_flag:
        bal = await s.get(AccountBalance, acct.id)
        if bal is not None:
            if item.presentment == 1:
                bal.cda_first_presentment += amount
            else:
                bal.cda_second_presentment += amount
            bal.cda_total_presentment = bal.cda_first_presentment + bal.cda_second_presentment
            bal.cda_funding_requirement = max(Decimal(0), -bal.current_available)  # presented items already reduced the available balance
    return t


# ---- decisions (PP-04) ----------------------------------------------------------------------------------------------------
async def decide(s: AsyncSession, ctx: Ctx | None, exc: PPException, decision: str, reason: str | None = None, system: bool = False) -> PPException:
    if exc.status != "open":
        raise AppError("ALREADY_ACTIONED", "This exception already has a decision.")
    acct = await s.get(Account, exc.account_id)
    now = clock.now()
    company = await s.get(Company, exc.company_id)
    if not system and exc.decision_cutoff_at and now > exc.decision_cutoff_at and exc.exception_date == clock.today().isoformat():
        raise AppError("CUTOFF_PASSED", f"The decision cut-off ({exc.decision_cutoff_at.astimezone(clock.tz):%H:%M} ET) has passed. The account's default decision applies.")
    if decision not in ("pay", "return"):
        raise AppError("VALIDATION_ERROR", "Decision must be pay or return.")
    if decision == "return" and not reason and not system:
        raise AppError("VALIDATION_ERROR", "Choose a return reason.")
    if decision == "return" and "POSTED_REVIEW" in (exc.reason_codes or []) and not system and not re.match(r"^R\d{2}(\s|$)", reason or ""):
        raise AppError("VALIDATION_ERROR", "Choose a Nacha return code for this item, such as R10 or R29.")
    # decisions above a threshold can require approval (company setting)
    thr = (company.settings_json or {}).get("pospay_approval_threshold") if company else None
    if thr and exc.amount >= Decimal(str(thr)) and not system and ctx is not None and not exc.pending_approval:
        from app.domain.approvals import service as approvals

        exc.pending_approval = True
        exc.return_reason = reason
        exc.decision_by = ctx.user_id
        req = await approvals.create_request(s, ctx, "pospay", exc.id, {"object": "pospay", "amount": exc.amount, "base_amount": exc.amount}, f"Positive pay decision ({decision}) {exc.amount:,.2f}", exc.amount, "USD")
        exc.ach_entry_ref = f"decision:{decision}:{req.id}"
        if req.status != "approved":
            return exc
    await _apply(s, exc, acct, decision, reason, ctx.user_id if ctx else None, "defaulted" if system else None)
    await audit(s, ctx, f"pospay.{decision}", "pp_exception", exc.id, after={"check": exc.check_number, "amount": str(exc.amount), "reason": reason}, company_id=exc.company_id)
    return exc


async def _apply(s: AsyncSession, exc: PPException, acct: Account, decision: str, reason: str | None, user_id: str | None, status_override: str | None = None) -> None:
    exc.decision_by, exc.decision_at = user_id, utcnow()
    exc.pending_approval = False
    exc.return_reason = reason if decision == "return" else None
    exc.status = status_override or ("paid" if decision == "pay" else "returned")
    from app.fileops.pospay25 import add_trail
    add_trail(exc, "Default applied" if status_override else "Decision made", f"{'Pay' if decision == 'pay' else 'Return'}{(' (' + reason + ')') if reason and decision == 'return' else ''}", "Portal")
    day = date.fromisoformat(exc.exception_date)
    if exc.kind == "check":
        item = await s.get(PresentedItem, exc.presented_item_id) if exc.presented_item_id else None
        issue = await s.get(CheckIssue, item.check_issue_id) if item and item.check_issue_id else None
        if decision == "pay" and item is not None:
            await pay_item(s, acct, item, issue, exc.amount, exc.payee_name, "exception_paid", posted_date=max(day, clock.today()) if False else clock.today())
        elif item is not None:
            item.match_status = "returned"
            if issue is not None:
                issue.status = "returned" if issue.status == "outstanding" else issue.status
            await core_banking.post(s, account_id=acct.id, dc="D", amount=exc.amount, rail="check_paid", bai_code="475", description=f"CHECK #{exc.check_number} RETURNED UNPAID - {reason or 'client decision'}"[:240],
                                    status="rejected", check_number=exc.check_number, pp_status="exception_returned", counterparty_name=exc.payee_name, image_front_key=exc.image_front_key,
                                    image_back_key=exc.image_back_key, category="Vendor payment", notify=False)
    elif "POSTED_REVIEW" in (exc.reason_codes or []):  # FI-128: the entry is already on the account, so accepting changes nothing and returning reverses it
        if decision == "return":
            await core_banking.post(s, account_id=acct.id, dc="C", amount=exc.amount, rail="return", bai_code="399", description=f"ACH DEBIT RETURNED {(reason or 'R29')[:3]} {exc.originator_name}"[:240], sec_code=exc.sec_code,
                                    rail_subtype=(reason or "R29")[:3], ach_company_name=exc.originator_name, ach_company_id=exc.originator_company_id, counterparty_name=exc.originator_name, category="Vendor payment", notify=False)
    else:  # ACH
        if decision == "pay":
            await core_banking.post(s, account_id=acct.id, dc="D", amount=exc.amount, rail="ach", bai_code="451", description=f"ACH DEBIT {exc.originator_name}", sec_code=exc.sec_code, rail_subtype=exc.sec_code,
                                    ach_company_name=exc.originator_name, ach_company_id=exc.originator_company_id, counterparty_name=exc.originator_name, category="Vendor payment")
        else:
            await core_banking.post(s, account_id=acct.id, dc="D", amount=exc.amount, rail="return", bai_code="456", description=f"ACH DEBIT RETURNED {reason or 'R29'} {exc.originator_name}"[:240],
                                    status="rejected", sec_code=exc.sec_code, rail_subtype=reason or "R29", ach_company_name=exc.originator_name, ach_company_id=exc.originator_company_id,
                                    counterparty_name=exc.originator_name, category="Vendor payment", notify=False)


async def apply_defaults(s: AsyncSession, now: datetime | None = None) -> int:
    """At the decision cut-off: apply each account's default decision to open exceptions (BO-09)."""
    now = now or clock.now()
    n = 0
    for exc in (await s.scalars(select(PPException).where(PPException.status == "open", PPException.decision_cutoff_at <= now))).all():
        company = await s.get(Company, exc.company_id)
        default = (company.settings_json or {}).get("default_pospay_decision", "return") if company else "return"
        if exc.pending_approval:  # a pending approval at cut-off falls back to the default too
            exc.pending_approval = False
        acct = await s.get(Account, exc.account_id)
        await _apply(s, exc, acct, default, "Default decision applied at cut-off" if default == "return" else None, None, "defaulted")
        await alerts.emit(s, "pp.default_applied", exc.company_id, title=f"Default decision ({default}) applied to check {exc.check_number or exc.originator_name}: {exc.amount:,.2f}", link="/fraud/positive-pay",
                          dedupe_key=f"ppdef:{exc.id}")
        n += 1
    return n


async def deadline_alerts(s: AsyncSession, now: datetime | None = None) -> int:
    now = now or clock.now()
    n = 0
    rows = (await s.execute(select(PPException.company_id, func.count(), func.min(PPException.decision_cutoff_at)).where(PPException.status == "open", PPException.decision_cutoff_at > now)
                            .group_by(PPException.company_id))).all()
    for cid, cnt, cutoff in rows:
        left = (cutoff - now).total_seconds() / 60
        if left <= 60:
            r = await alerts.emit(s, "pp.deadline", cid, title=f"{cnt} positive pay exception(s) need a decision within {int(left)} minutes", link="/fraud/positive-pay",
                                  extra={"minutes": left}, dedupe_key=f"ppdl:{cid}:{clock.today()}")
            n += len(r)
    return n


# ---- ACH filters (PP-06) ----------------------------------------------------------------------------------------------------
async def evaluate_ach(s: AsyncSession, acct: Account, originator_id: str, originator_name: str, sec: str, amount: Decimal, direction: str = "debit") -> tuple[str, list[str], str | None]:
    """Returns (action, reasons, return_code): action in allow | exception | return."""
    rules = (await s.scalars(select(AchFilterRule).where(AchFilterRule.account_id == acct.id, AchFilterRule.direction == direction))).all()
    has_stop = await s.scalar(select(StopPayment.id).where(StopPayment.account_id == acct.id, StopPayment.kind == "ach", StopPayment.status == "active").limit(1))
    if not rules and not has_stop:
        return "allow", [], None
    modes = {r.mode for r in rules}
    if "block_all" in modes:
        return "return", ["UNAUTHORISED_ORIGINATOR"], "R29" if sec in ("CCD", "CTX") else "R10"
    stops = (await s.scalars(select(StopPayment).where(StopPayment.account_id == acct.id, StopPayment.kind == "ach", StopPayment.status == "active"))).all()
    for st in stops:  # NOTE-01 ACH stop: company ID, optional exact amount, date range
        if st.ach_company_id == originator_id and (st.ach_from or "") <= clock.today().isoformat() <= (st.ach_to or "9999") and (st.amount is None or st.amount == amount):
            st.hit_count += 1
            return "return", ["UNAUTHORISED_ORIGINATOR"], "R08"
    if "allow_all" in modes and "allow_listed" not in modes:
        return "allow", [], None
    listed = [r for r in rules if r.mode == "allow_listed" and r.originator_company_id == originator_id and r.approval_status == "approved"]
    if not listed:
        return "exception", ["UNAUTHORISED_ORIGINATOR"], "R29"
    from app.domain.pospay.ach_rules import matches  # rule types, effective and expiry dates (NOTE-16)
    first_reason = None
    for r in listed:
        ok, why = matches(r, amount)
        if ok and (not r.sec_codes or sec in r.sec_codes):
            return "allow", [], None
        first_reason = first_reason or (why if not ok else "SEC_NOT_ALLOWED")
    return "exception", [first_reason or "UNAUTHORISED_ORIGINATOR"], "R29"
    return "allow", [], None


async def ach_inbound(s: AsyncSession, acct: Account, originator_name: str, originator_id: str, sec: str, amount: Decimal, direction: str = "debit", entry_desc: str = "DEBIT") -> dict:
    action, reasons, rc = await evaluate_ach(s, acct, originator_id, originator_name, sec, amount, direction)
    if action == "allow":
        t = await core_banking.post(s, account_id=acct.id, dc="D" if direction == "debit" else "C", amount=amount, rail="ach", bai_code="451" if direction == "debit" else "142",
                                    description=f"ACH {direction.upper()} {originator_name} {entry_desc}", sec_code=sec, rail_subtype=sec, ach_company_name=originator_name, ach_company_id=originator_id,
                                    ach_entry_desc=entry_desc, counterparty_name=originator_name.title(), trace_number=f"02100002{uuid7()[-7:].replace('-', '0')[:7]}", category="Vendor payment")
        return {"result": "posted", "transaction_id": t.id}
    if action == "return":
        t = await core_banking.post(s, account_id=acct.id, dc="D", amount=amount, rail="return", bai_code="456", description=f"ACH {direction.upper()} BLOCKED & RETURNED {rc} {originator_name}"[:240], status="rejected",
                                    sec_code=sec, rail_subtype=rc, ach_company_name=originator_name, ach_company_id=originator_id, counterparty_name=originator_name.title(), notify=False)
        await alerts.emit(s, "ach.blocked", acct.company_id, title=f"Blocked ACH {direction} from {originator_name}: {amount:,.2f}", body=f"Returned as {rc}. Account {acct.nickname}.", link="/fraud/ach-filters",
                          dedupe_key=f"achblk:{t.id}")
        return {"result": "returned", "return_code": rc, "transaction_id": t.id}
    company = await s.get(Company, acct.company_id)
    exc = PPException(id=uuid7(), company_id=acct.company_id, account_id=acct.id, kind="ach", ach_entry_ref=f"ACH{uuid7()[-8:].upper()}", amount=amount, originator_name=originator_name,
                      originator_company_id=originator_id, sec_code=sec, reason_codes=reasons, status="open", decision_cutoff_at=decision_cutoff(company), exception_date=clock.today().isoformat())
    s.add(exc)
    await s.flush()
    bus.publish("positive_pay.exception_created", {"company_id": acct.company_id, "exception_id": exc.id, "account_id": acct.id, "amount": str(amount), "reasons": reasons})
    await alerts.emit(s, "pp.exceptions", acct.company_id, title=f"ACH debit exception: {originator_name} {amount:,.2f}", body=REASON_TEXT[reasons[0]], link="/fraud/positive-pay", dedupe_key=f"ppx:{exc.id}")
    return {"result": "exception", "exception_id": exc.id}


# ---- jobs --------------------------------------------------------------------------------------------------------------------
async def mark_stale(s: AsyncSession) -> int:
    n = 0
    for company in (await s.scalars(select(Company))).all():
        days = int((company.settings_json or {}).get("stale_check_days", 180))
        cutoff = (clock.today() - timedelta(days=days)).isoformat()
        for i in (await s.scalars(select(CheckIssue).where(CheckIssue.company_id == company.id, CheckIssue.status == "outstanding", CheckIssue.stale.is_(False), CheckIssue.issue_date < cutoff))).all():
            i.stale, i.status = True, "stale"
            n += 1
    return n


async def renew_and_expire_stops(s: AsyncSession) -> int:
    n = 0
    today = clock.today()
    for sp in (await s.scalars(select(StopPayment).where(StopPayment.status == "active", StopPayment.expires_at <= (today + timedelta(days=7)).isoformat()))).all():
        if sp.auto_renew:
            sp.expires_at = (date.fromisoformat(sp.expires_at) + timedelta(days=30 * sp.duration_months)).isoformat()
        elif sp.expires_at < today.isoformat():
            sp.status = "expired"
        else:
            continue
        n += 1
    return n


_ = (Any, Transaction)
