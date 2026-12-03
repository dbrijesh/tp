"""FOPS-36: configurable partner feeds. A feed ties a data source to a layout from the layout catalogue; a workflow supplies the schedule, destination and approval, so changes go through maker-checker."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.clock import clock
from app.fileops import codec, registry

SOURCES = {
    "accounts": "Accounts (reference, type, balance owner, status)",
    "payments_today": "Payments with a value date of today",
    "users": "Portal users and their status",
}


class FeedError(Exception):
    pass


@lru_cache(maxsize=1)
def catalogue() -> dict[str, dict]:
    raw = yaml.safe_load((Path(__file__).parent / "feeds.yaml").read_text(encoding="utf-8"))["feeds"]
    return {f["code"]: f for f in raw}


def validate_catalogue() -> list[str]:
    """Problems with the feed catalogue, in plain words. Empty when it is sound."""
    out = []
    for f in catalogue().values():
        if f["source"] not in SOURCES:
            out.append(f"{f['code']}: unknown source {f['source']}.")
        if f["layout"] not in registry.layouts():
            out.append(f"{f['code']}: unknown layout {f['layout']}.")
        if f["partner"] not in registry.partners():
            out.append(f"{f['code']}: unknown partner {f['partner']}.")
    return out


async def _rows(s: AsyncSession, source: str) -> list[dict]:
    """Every source yields the same four generic keys (ref, kind, amount, status) so any layout can use any source; extras are there for layouts that want them."""
    if source == "payments_today":
        from app.models.payments import Payment
        return [{"ref": p.reference, "kind": p.rail, "amount": p.amount, "status": p.status, "company_id": p.company_id}
                for p in (await s.scalars(select(Payment).where(Payment.value_date == clock.today().isoformat()).order_by(Payment.reference))).all()]
    if source == "users":
        from app.models.identity import User
        return [{"ref": u.login_id, "kind": "user", "amount": Decimal(0), "status": u.status, "company_id": u.company_id} for u in (await s.scalars(select(User).order_by(User.login_id))).all()]
    from app.models.accounts import Account, AccountBalance
    rows = (await s.execute(select(Account, AccountBalance.current_ledger).outerjoin(AccountBalance, AccountBalance.account_id == Account.id).where(Account.is_external.is_(False)).order_by(Account.company_id, Account.id))).all()
    return [{"ref": security.decrypt(a.account_number_enc) if a.account_number_enc else a.account_number_last4, "kind": a.account_subtype, "amount": bal or Decimal(0), "status": a.status, "company_id": a.company_id} for a, bal in rows]


async def build(s: AsyncSession, code: str) -> tuple[str, bytes, int]:
    """Build the feed's file: header, one detail per source row, trailer, in the feed's layout."""
    f = catalogue().get(code)
    if f is None:
        raise FeedError(f"Feed {code} is not in the catalogue.")
    lay = registry.get_layout(f["layout"])
    if lay is None:
        raise FeedError(f"The layout {f['layout']} was not found.")
    recs = {r.code: r for r in lay.records}
    rows = await _rows(s, f["source"])
    today = clock.today()
    out: list[bytes] = []
    if "H" in recs:
        out.append(codec.build_record({"rec": "H", "file_date": today.isoformat(), "interface": f["code"][:12], "seq": 1}, lay, recs["H"]))
    if lay.kind == "delimited":
        out.append(",".join(fl.name for fl in recs["D"].fields).encode())                    # header row the partner reads column names from
    total = Decimal(0)
    for r in rows:
        out.append(codec.build_record({"rec": "D", **{fl.name: r.get(fl.name) for fl in recs["D"].fields if fl.name != "rec"}}, lay, recs["D"]))
        total += Decimal(str(r["amount"]))
    if "T" in recs:
        out.append(codec.build_record({"rec": "T", "count": len(rows), "total": total}, lay, recs["T"]))
    name = f["file_name"].replace("{yyyymmdd}", today.strftime("%Y%m%d")).replace("{yymmdd}", today.strftime("%y%m%d"))
    return name, codec.join_records(out, lay), len(rows)
