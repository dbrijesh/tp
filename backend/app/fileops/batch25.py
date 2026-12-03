"""Batch jobs BJ-23..BJ-26 (addendum v2.2 section 6) and the scheduled purge jobs PJ-01..PJ-18."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.fileops import purge
from app.sam import params


def _p(key: str, default: int) -> int:
    try:
        v = params.get(key)
        return int(v) if v is not None else default
    except Exception:  # noqa: BLE001
        return default


async def bj_23(s: AsyncSession) -> dict:
    """Secure message housekeeping: resolved threads close after N days, closed threads are archived, expired shared documents are removed from view."""
    from app.models.comms import MessageThread
    from app.models.platform import Document
    n_days = _p("messaging.autoclose_days", 7)
    cut = (clock.now() - timedelta(days=n_days)).date().isoformat()
    closed = archived = 0
    for t in (await s.scalars(select(MessageThread).where(MessageThread.status == "resolved", MessageThread.last_message_at < cut))).all():
        t.status = "closed"
        closed += 1
    arch_cut = (clock.now() - timedelta(days=30)).date().isoformat()
    for t in (await s.scalars(select(MessageThread).where(MessageThread.status == "closed", MessageThread.archived.is_(False), MessageThread.last_message_at < arch_cut))).all():
        t.archived = True
        archived += 1
    expired = 0
    today = clock.today().isoformat()
    for d in (await s.scalars(select(Document).where(Document.kind == "shared"))).all():
        exp = (d.related_json or {}).get("expires_on")
        if exp and exp < today and not (d.related_json or {}).get("expired"):
            d.related_json = {**d.related_json, "expired": True}
            expired += 1
    return {"threads_closed": closed, "threads_archived": archived, "documents_expired": expired}


async def bj_24(s: AsyncSession) -> dict:
    """Scheduled alert evaluation: balance and target alerts for every account with a balance, and ACH rule expiry warnings."""
    from app.domain.alerts import service as alerts
    from app.domain.pospay import ach_rules
    from app.models.accounts import Account, AccountBalance
    hits = 0
    for acct, bal in (await s.execute(select(Account, AccountBalance).join(AccountBalance, AccountBalance.account_id == Account.id).where(Account.is_external.is_(False)))).all():
        hits += await alerts.balance_threshold_hits(s, acct, bal)
    return {"balance_alerts": hits, "rule_expiry_alerts": await ach_rules.expiry_alerts(s)}


async def bj_25(s: AsyncSession) -> dict:
    """Future-dated payment warehouse: payments due today are released to the rails, after a last look at the recipient. A recipient put on hold or failing prenote stops the payment and tells the initiator."""
    from app.domain.alerts import service as alerts
    from app.domain.payments import service as pay, statemachine as sm
    from app.models.payments import Payee, Payment
    today = clock.today().isoformat()
    held = 0
    due = (await s.scalars(select(Payment).where(Payment.status == "SCHEDULED", Payment.effective_date <= today))).all()
    for p in due:
        payee = await s.get(Payee, p.payee_id) if p.payee_id else None
        if payee is not None and payee.status in ("hold", "prenote_failed"):
            p.hold_type = "recipient"
            await sm.transition(s, p, "ON_HOLD", "system", f"Not sent: the recipient is {payee.status.replace('_', ' ')}. Review the recipient, then release or cancel the payment.")
            await alerts.emit(s, "pay.failed", p.company_id, title=f"Payment {p.reference} was not sent because the recipient needs attention", link=f"/payments/{p.id}", user_id=p.created_by, dedupe_key=f"warehouse:{p.id}")
            held += 1
    released = await pay.release_scheduled(s)
    rechecked = await pay.recheck_holds(s)
    return {"released": released, "held_for_recipient": held, "holds_rechecked": rechecked}


async def bj_26(s: AsyncSession) -> dict:
    """Billing extract build for FI-137 and FI-138: aggregate the day's usage counts and enrolment changes ahead of the 22:00 files, and keep the totals for reconciliation with the R-BIL reports."""
    from app.fileops import extracts, registry
    _, svc_data, n_svc, _t = await extracts.billing_service(s, registry.interfaces()["FI-137"])
    _, cnt_data, n_cnt, total = await extracts.billing_counts(s, registry.interfaces()["FI-138"])
    return {"service_records": n_svc, "count_records": n_cnt, "items_counted": int(total), "bytes": len(svc_data) + len(cnt_data)}


def _purge_handler(code: str):  # noqa: ANN202
    async def fn(s: AsyncSession) -> dict:
        r = await purge.run(s, code, dry_run=False, trigger="schedule")
        return {"removed": sum(v for v in r.counts_json.values() if isinstance(v, int)), "skipped_legal_hold": r.skipped_hold, "failed": 1 if r.status == "Failed" else 0}
    return fn


HANDLERS = {"BJ-23": bj_23, "BJ-24": bj_24, "BJ-25": bj_25, "BJ-26": bj_26, **{c: _purge_handler(c) for c in purge.JOBS}}
_ = func
