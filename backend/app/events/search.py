"""One search index (SAM-127..129): SQLite FTS5 with the trigram tokenizer, over companies, holding companies, accounts, users, payments, payees, IP addresses and cases.

Privacy: account numbers are never stored here, only the last four digits. Scope: results are always filtered by the staff member's data scope (`scope_company_ids`; None means all).
Ranking: exact key match first (reference, UETR, trace number, account last four), then trigram rank blended with a fuzzy name score, then recency."""
from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.port import subscriber

TYPES = ("company", "holding", "account", "user", "payment", "payee", "case", "ip", "file")
_WORD = re.compile(r"[A-Za-z0-9\-_.]{2,}")


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


async def upsert(s: AsyncSession, entity_type: str, entity_id: str, *, title: str, body: str = "", keys: str = "", company_id: str | None = None, holding_company_id: str | None = None) -> None:
    ref = (await s.execute(text("SELECT doc_rowid FROM search_ref WHERE entity_type=:t AND entity_id=:i"), {"t": entity_type, "i": entity_id})).first()
    if ref:
        await s.execute(text("DELETE FROM search_doc WHERE rowid=:r"), {"r": ref[0]})
    res = await s.execute(text("INSERT INTO search_doc(entity_type, entity_id, company_id, holding_company_id, title, body, keys) VALUES (:t,:i,:c,:h,:ti,:b,:k)"),
                          {"t": entity_type, "i": entity_id, "c": company_id, "h": holding_company_id, "ti": _clean(title), "b": _clean(body), "k": _clean(keys).lower()})
    rid = res.lastrowid
    await s.execute(text("INSERT INTO search_ref(entity_type, entity_id, doc_rowid) VALUES (:t,:i,:r) ON CONFLICT(entity_type, entity_id) DO UPDATE SET doc_rowid=excluded.doc_rowid"),
                    {"t": entity_type, "i": entity_id, "r": rid})


async def remove(s: AsyncSession, entity_type: str, entity_id: str) -> None:
    ref = (await s.execute(text("SELECT doc_rowid FROM search_ref WHERE entity_type=:t AND entity_id=:i"), {"t": entity_type, "i": entity_id})).first()
    if ref:
        await s.execute(text("DELETE FROM search_doc WHERE rowid=:r"), {"r": ref[0]})
        await s.execute(text("DELETE FROM search_ref WHERE entity_type=:t AND entity_id=:i"), {"t": entity_type, "i": entity_id})


# ---- document builders (one per entity type) ---------------------------------------------------------------------------------------------
async def index_entity(s: AsyncSession, entity_type: str, entity_id: str) -> bool:
    """Rebuild one document from the live row. Returns False if the row is gone (its document is removed)."""
    from app.models.accounts import Account
    from app.models.fraud import FraudCase
    from app.models.identity import Company, User
    from app.models.payments import Payee, Payment
    from app.models.sam import HoldingCompany

    if entity_type == "company":
        c = await s.get(Company, entity_id)
        if c:
            await upsert(s, "company", c.id, title=c.name, body=f"{c.short_code} {c.segment} {c.status} {c.tier}", keys=c.short_code, company_id=c.id, holding_company_id=c.holding_company_id)
            return True
    elif entity_type == "holding":
        h = await s.get(HoldingCompany, entity_id)
        if h:
            await upsert(s, "holding", h.id, title=h.name, body=f"{h.code} {h.segment} {h.country}", keys=h.code, holding_company_id=h.id)
            return True
    elif entity_type == "account":
        a = await s.get(Account, entity_id)
        if a and not a.is_external:
            await upsert(s, "account", a.id, title=a.nickname or f"Account ending {a.account_number_last4}", body=f"ending {a.account_number_last4} {a.account_subtype} {a.currency} {a.status}",
                         keys=f"{a.account_number_last4}", company_id=a.company_id)
            return True
    elif entity_type == "user":
        u = await s.get(User, entity_id)
        if u and u.status != "deleted":
            await upsert(s, "user", u.id, title=u.display_name, body=f"{u.login_id} {u.status} {u.user_type}", keys=u.login_id, company_id=u.company_id)
            return True
    elif entity_type == "payment":
        p = await s.get(Payment, entity_id)
        if p:
            await upsert(s, "payment", p.id, title=f"{p.reference} {p.payee_name or ''}".strip(), body=f"{p.rail} {p.status} {p.amount} {p.currency} {p.value_date} {p.status_reason or ''}",
                         keys=" ".join(x for x in (p.reference, p.uetr, p.trace_number, p.customer_reference) if x), company_id=p.company_id)
            return True
    elif entity_type == "payee":
        y = await s.get(Payee, entity_id)
        if y:
            await upsert(s, "payee", y.id, title=y.name, body=f"{getattr(y, 'status', '')} {getattr(y, 'country', '')}", company_id=y.company_id)
            return True
    elif entity_type == "case":
        k = await s.get(FraudCase, entity_id)
        if k:
            await upsert(s, "case", k.id, title=f"{k.case_number} {k.type}", body=f"{k.severity} {k.status}", keys=k.case_number, company_id=k.company_id)
            return True
    await remove(s, entity_type, entity_id)
    return False


async def rebuild(s: AsyncSession, limit_payments: int = 20000) -> dict[str, int]:
    """SAM-127: full rebuild, used on first start and by BJ-33's nightly repair. Cheap enough for the medium seed."""
    from app.models.accounts import Account
    from app.models.fraud import FraudCase
    from app.models.identity import Company, User
    from app.models.payments import Payee, Payment
    from app.models.platform import AuditEvent
    from app.models.sam import HoldingCompany

    await s.execute(text("DELETE FROM search_doc"))
    await s.execute(text("DELETE FROM search_ref"))
    out: dict[str, int] = {}
    for et, model, where, lim in (("holding", HoldingCompany, None, None), ("company", Company, None, None), ("account", Account, Account.is_external.is_(False), None), ("user", User, User.status != "deleted", None),
                                  ("payee", Payee, None, None), ("case", FraudCase, None, None), ("payment", Payment, None, limit_payments)):
        q = select(model.id)
        if where is not None:
            q = q.where(where)
        if lim:
            q = q.order_by(model.created_at.desc()).limit(lim)
        ids = (await s.scalars(q)).all()
        for i in ids:
            await index_entity(s, et, i)
        out[et] = len(ids)
    ips = (await s.execute(select(AuditEvent.ip, AuditEvent.company_id).where(AuditEvent.ip.is_not(None)).distinct().limit(5000))).all()
    for ip, cid in ips:
        await upsert(s, "ip", f"{ip}:{cid or ''}", title=ip, body="ip address seen in audit", keys=ip, company_id=cid)
    out["ip"] = len(ips)
    return out


# ---- query ---------------------------------------------------------------------------------------------------------------------------------
def _match_expr(q: str) -> str | None:
    """Trigram search matches substrings of three or more characters. To tolerate typos, OR together the trigrams of each word: a misspelt name still shares most of its trigrams."""
    grams: list[str] = []
    for w in _WORD.findall(q.lower()):
        if len(w) < 3:
            continue
        grams += [w[i:i + 3] for i in range(len(w) - 2)] if len(w) > 4 else [w]
    grams = list(dict.fromkeys(grams))[:24]
    return " OR ".join('"' + g.replace('"', "") + '"' for g in grams) if grams else None


async def search(s: AsyncSession, q: str, *, types: list[str] | None = None, scope_company_ids: list[str] | None = None, limit: int = 25) -> list[dict]:
    q = _clean(q)
    if len(q) < 2:
        return []
    want = [t for t in (types or TYPES) if t in TYPES]
    qkey = q.lower()
    rows: dict[tuple[str, str], dict] = {}

    def keep(r: Any, exact: bool) -> None:
        d = {"entity_type": r[0], "entity_id": r[1], "company_id": r[2], "holding_company_id": r[3], "title": r[4], "body": r[5], "keys": r[6], "exact": exact}
        rows.setdefault((d["entity_type"], d["entity_id"]), d)
        if exact:
            rows[(d["entity_type"], d["entity_id"])]["exact"] = True

    cols = "entity_type, entity_id, company_id, holding_company_id, title, body, keys"
    # 1. exact key match on any whitespace-separated key (a payment reference, UETR, trace number, account last four, IP address)
    if len(q) >= 3:
        for r in (await s.execute(text(f'SELECT {cols} FROM search_doc WHERE search_doc MATCH :m LIMIT 200'), {"m": f'keys:"{qkey.replace(chr(34), "")}"'})).all():
            if qkey in r[6].split():
                keep(r, True)
    # 2. fuzzy
    m = _match_expr(q)
    if m:
        for r in (await s.execute(text(f"SELECT {cols} FROM search_doc WHERE search_doc MATCH :m ORDER BY rank LIMIT 300"), {"m": m})).all():
            keep(r, False)
    out = []
    for d in rows.values():
        if d["entity_type"] not in want:
            continue
        if scope_company_ids is not None and d["company_id"] not in scope_company_ids and d["entity_type"] != "holding":
            continue
        d["score"] = 1000 if d["exact"] else max(fuzz.WRatio(qkey, d["title"].lower()), fuzz.partial_ratio(qkey, (d["title"] + " " + d["body"]).lower()) * 0.8)
        out.append(d)
    out.sort(key=lambda d: (-d["score"], d["title"]))
    return [{k: v for k, v in d.items() if k != "keys"} for d in out[:limit]]


# ---- subscriber: keep the index current after each commit ----------------------------------------------------------------------------------------
_INDEXED_SUBJECTS = {"payment": "payment", "payee": "payee", "company": "company", "user": "user", "account": "account", "fraud_case": "case", "holding_company": "holding"}


@subscriber("search_indexer")
async def _indexer(s: AsyncSession, brief: dict) -> None:
    et = _INDEXED_SUBJECTS.get(brief.get("subject_type") or "")
    if et and brief.get("subject_id"):
        await index_entity(s, et, brief["subject_id"])
