"""Outbound extracts for the addendum v2.2 interfaces: FI-137 billing service, FI-138 billing counts, FI-140 user state, FI-139 configurable. Each returns (file name, bytes, record count, total).
Account numbers are never written in full: files carry the last four digits, as the other outbound files do. Counts come from the same tables the R-BIL reports read, so they agree."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import clock
from app.models.accounts import Account
from app.models.entitlements import Role, UserRole
from app.models.identity import Company, MfaFactor, User
from app.models.payments import Payment
from app.models.sam import ProductEnrollment

FEE_CODES = {"ach_credit": "ACH001", "ach_debit": "ACH002", "wire_domestic": "WIR001", "wire_intl": "WIR002", "book": "BKT001", "instant": "RTP001", "check": "CHK001", "card": "CRD001"}
W = 100


def host_name(iface: dict, stamp: str) -> str:
    return f"{iface.get('host_file_name') or iface['id']}.{stamp}"


def _line(s: str) -> str:
    return s.ljust(W)[:W]


def _header(iface: dict, d: str, n_note: str = "") -> str:
    return _line(f"H{d}{iface['id']:<8}{n_note}")


async def _charge_accounts(s: AsyncSession) -> dict[str, str]:
    rows = (await s.execute(select(Account.company_id, func.min(Account.account_number_last4)).where(Account.is_external.is_(False)).group_by(Account.company_id))).all()
    return {c: l4 for c, l4 in rows}


# Payments that reached the bank are billable. R-BIL-03 uses this same list, so the count file and the report agree.
BILLABLE = ["AWAITING_TRANSMISSION", "TRANSMITTED", "ACKNOWLEDGED", "COMPLETED", "RETURNED", "REVERSED"]


async def billing_service(s: AsyncSession, iface: dict) -> tuple[str, bytes, int, Decimal]:
    """FI-137 (BOFCBILLSVC2): one record per company and billable service: product and feature, fee code, class of service, enrollment dates, status, charge account."""
    d = clock.today().strftime("%Y%m%d")
    month_end = (clock.today() + timedelta(days=1)).day == 1
    cos = {c.id: (c.short_code, c.cos_code or "STD") for c in (await s.scalars(select(Company))).all()}
    charge = await _charge_accounts(s)
    lines = [_header(iface, d, "FULL" if month_end else "CHANGES")]
    enr = (await s.scalars(select(ProductEnrollment).order_by(ProductEnrollment.company_id, ProductEnrollment.product_code))).all()
    n = 0
    for e in enr:
        if e.company_id not in cos:
            continue
        code, cos_code = cos[e.company_id]
        for feat in (e.features_json or [None]):
            n += 1
            fee = f"{e.product_code[:3].upper()}{(str(feat) if feat else 'BASE')[:3].upper()}"
            lines.append(_line(f"D{code:<12}{charge.get(e.company_id, ''):>4} {e.product_code:<8}{str(feat or 'BASE')[:16]:<16}{fee:<8}{cos_code:<6}{e.enrolled_on or '':<10}{e.ended_on or '':<10}{e.status[:1].upper()}"))
    lines.append(_line(f"T{n:08d}"))
    return host_name(iface, d), ("\n".join(lines) + "\n").encode(), n, Decimal(0)


async def billing_counts(s: AsyncSession, iface: dict) -> tuple[str, bytes, int, Decimal]:
    """FI-138 (BOFCBILLCNT): one record per company, account, fee code and business date with the day's item counts."""
    day = clock.today().isoformat()
    d = day.replace("-", "")
    codes = {c.id: c.short_code for c in (await s.scalars(select(Company))).all()}
    l4 = {a.id: a.account_number_last4 for a in (await s.scalars(select(Account))).all()}
    pays = (await s.scalars(select(Payment).where(Payment.value_date == day, Payment.status.in_(BILLABLE)))).all()
    cnt: Counter = Counter()
    for p in pays:
        cnt[(p.company_id, p.debit_account_id, FEE_CODES.get(p.rail, "OTH001"))] += 1
    from app.fileops import special
    from app.models.fileops import SpecialReport
    for r in (await s.scalars(select(SpecialReport).where(func.date(SpecialReport.created_at) == day))).all():  # SRP-11: every report delivered counts toward billing
        cnt[(r.company_id, r.account_id, special.products().get(r.product_code, {}).get("fee_code", "SRP009"))] += 1
    lines = [_header(iface, d, "FINAL" if (clock.today() + timedelta(days=1)).day == 1 else "DAILY")]
    total = 0
    for (cid, aid, fee), k in sorted(cnt.items(), key=lambda x: (codes.get(x[0][0], ""), x[0][2])):
        total += k
        lines.append(_line(f"D{codes.get(cid, '?'):<12}{l4.get(aid, ''):>4} {fee:<8}{d}{k:09d}"))
    lines.append(_line(f"T{len(cnt):08d}{total:015d}"))
    return host_name(iface, d), ("\n".join(lines) + "\n").encode(), len(cnt), Decimal(total)


async def user_state(s: AsyncSession, iface: dict) -> tuple[str, bytes, int, Decimal]:
    """FI-140 (USERSTATE): a full snapshot of every client and staff user for the security team's access reviews. Comma separated, with a header row; no secrets, token serials masked."""
    d = clock.today().strftime("%Y%m%d")
    comp = {c.id: c.short_code for c in (await s.scalars(select(Company))).all()}
    mfa: dict[str, list[str]] = {}
    for f in (await s.scalars(select(MfaFactor))).all():
        mfa.setdefault(f.user_id, []).append(f.type + (f":***{(f.label or '')[-4:]}" if f.type == "hw_token" and f.label else ""))
    roles = {r.id: r.name for r in (await s.scalars(select(Role))).all()}
    ur: dict[str, list[str]] = {}
    for u_id, r_id in (await s.execute(select(UserRole.user_id, UserRole.role_id))).all():
        ur.setdefault(u_id, []).append(roles.get(r_id, "?"))
    users = (await s.scalars(select(User).order_by(User.login_id))).all()
    now = clock.bank_now()
    out = ["user_id,login_id,user_type,company,status,created,last_login,failed_attempts,locked,mfa_methods,roles,staff_role"]
    for u in users:
        locked = bool(u.locked_until and u.locked_until > now) or u.status == "locked"
        out.append(",".join([u.id, u.login_id, u.user_type, comp.get(u.company_id, ""), u.status, str(u.created_at)[:10], str(u.last_login_at or "")[:19], str(u.failed_attempts), "Y" if locked else "N",
                             "|".join(sorted(mfa.get(u.id, []))), "|".join(sorted(ur.get(u.id, []))), u.staff_role or ""]))
    return host_name(iface, d) + ".csv", ("\n".join(out) + "\n").encode(), len(users), Decimal(0)


async def configurable(s: AsyncSession, iface: dict) -> tuple[str, bytes, int, Decimal]:
    """FI-139 (Diamond) and any interface set up as configurable: the bank chooses the source in SAM (`query`: accounts, payments_today or users). Defaults to the account list."""
    d = clock.today().strftime("%Y%m%d")
    q = (iface.get("query") or "accounts").lower()
    lines = [_header(iface, d, q.upper())]
    if q == "payments_today":
        rows = (await s.scalars(select(Payment).where(Payment.value_date == clock.today().isoformat()))).all()
        body = [f"D{p.reference:<24}{p.rail:<14}{p.amount:>18}" for p in rows]
        total = sum((p.amount for p in rows), Decimal(0))
    else:
        rows = (await s.scalars(select(Account).where(Account.is_external.is_(False)).order_by(Account.company_id, Account.account_number_last4))).all()
        body = [f"D{a.account_number_last4:>4} {a.account_type:<24}{a.currency if hasattr(a, 'currency') else 'USD'}" for a in rows]
        total = Decimal(0)
    lines += [_line(b) for b in body] + [_line(f"T{len(body):08d}")]
    return host_name(iface, d), ("\n".join(lines) + "\n").encode(), len(body), total
