"""Sanctions screening (FRD-11): Jaro-Winkler + token-set fuzzy match against seeded OFAC/EU/UN/UK style lists (fictional names)."""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz
from rapidfuzz.distance import JaroWinkler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import uuid7
from app.models.fraud import SanctionsListEntry, SanctionsWhitelist, ScreeningHit

DEFAULT_THRESHOLD = 88
_STOP = {"ltd", "llc", "inc", "co", "company", "corp", "corporation", "the", "of", "sa", "gmbh", "plc", "bank", "holdings", "holding", "limited"}
_cache: list[tuple[SanctionsListEntry, list[str]]] | None = None


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", t)).strip()


def _tokens(t: str) -> list[str]:
    return [x for x in norm(t).split() if x not in _STOP]


def similarity(a: str, b: str) -> int:
    """Max of whole-string Jaro-Winkler and token-set ratio (handles reordered words such as 'Meridian Northern Trading')."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0
    jw = JaroWinkler.similarity(na, nb) * 100
    ta, tb = " ".join(sorted(_tokens(a))), " ".join(sorted(_tokens(b)))
    ts = fuzz.token_set_ratio(ta, tb) if ta and tb and min(len(_tokens(a)), len(_tokens(b))) >= 2 else 0
    return int(round(max(jw, ts)))


async def _entries(s: AsyncSession, reload: bool = False) -> list[tuple[SanctionsListEntry, list[str]]]:
    global _cache
    if _cache is None or reload:
        rows = (await s.scalars(select(SanctionsListEntry))).all()
        for r in rows:
            s.expunge(r)
        _cache = [(r, [r.name, *(r.aliases_json or [])]) for r in rows]
    return _cache


def reset_cache() -> None:
    global _cache
    _cache = None


async def threshold(s: AsyncSession) -> int:
    """Configurable threshold, kept as a bank-wide config row in fraud_rule (code sanctions_threshold)."""
    from app.models.fraud import FraudRule

    row = await s.scalar(select(FraudRule).where(FraudRule.code == "sanctions_threshold"))
    try:
        return int((row.conditions_json or {}).get("threshold", DEFAULT_THRESHOLD)) if row is not None else DEFAULT_THRESHOLD
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD


async def screen_text(s: AsyncSession, text: str, thr: int | None = None, limit: int = 5) -> list[dict]:
    thr = thr or DEFAULT_THRESHOLD
    out = []
    for e, names in await _entries(s):
        best = max((similarity(text, n) for n in names), default=0)
        if best >= thr:
            out.append({"entry_id": e.id, "entry_name": e.name, "list_name": e.list_name, "country": e.country, "score": best, "type": e.type})
    return sorted(out, key=lambda h: -h["score"])[:limit]


async def screen_parties(s: AsyncSession, company_id: str | None, object_type: str, object_id: str, parties: list[tuple[str, str]], force: bool = False, thr: int | None = None) -> list[dict]:
    """Screen (text, role) pairs. Creates open ScreeningHit rows for the bank compliance queue; whitelisted names are skipped.
    `force` creates a hit on the first party (demo magic amount) so the flow can always be shown."""
    thr = thr or await threshold(s)
    existing = (await s.scalars(select(ScreeningHit).where(ScreeningHit.object_id == object_id))).all()
    if existing and any(h.status == "true_positive" for h in existing):
        return [{"entry_id": h.entry_id, "score": h.score} for h in existing if h.status == "true_positive"]
    wl = {norm(w.name) for w in (await s.scalars(select(SanctionsWhitelist).where((SanctionsWhitelist.company_id == company_id) | (SanctionsWhitelist.company_id.is_(None))))).all()}
    hits: list[dict] = []
    done = {(h.matched_text, h.entry_id) for h in existing}
    for text, role in parties:
        if not text or norm(text) in wl:
            continue
        found = await screen_text(s, text, thr, 3)
        if not found and force and not hits:
            e = (await _entries(s))[0][0]
            found = [{"entry_id": e.id, "entry_name": e.name, "list_name": e.list_name, "score": 99, "country": e.country, "type": e.type}]
        for h in found[:1]:
            if (text[:200], h["entry_id"]) in done:
                if any(x.status == "open" for x in existing if x.matched_text == text[:200]):
                    hits.append(h)
                continue
            s.add(ScreeningHit(id=uuid7(), company_id=company_id, object_type=object_type, object_id=object_id, matched_text=text[:200], party_role=role, entry_id=h["entry_id"],
                               entry_name=h["entry_name"], list_name=h["list_name"], score=h["score"], status="open"))
            hits.append(h)
    if hits:
        await s.flush()
    return hits


async def decide(s: AsyncSession, ctx, hit: ScreeningHit, decision: str, reason: str, whitelist: bool = False) -> ScreeningHit:
    """True positive: block and freeze (payment rejected, payee frozen). False positive: release with a documented reason and optional whitelist."""
    from app.domain.payments import service as pay
    from app.domain.payments import statemachine as sm
    from app.models.payments import Payee, Payment

    if hit.status != "open":
        raise AppError("ALREADY_ACTIONED", "This screening hit has already been decided.")
    if decision not in ("true_positive", "false_positive"):
        raise AppError("VALIDATION_ERROR", "Decision must be true_positive or false_positive.")
    if len(reason.strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Document a reason for the decision.")
    hit.status, hit.decided_by, hit.reason = decision, ctx.user_id, reason
    if decision == "false_positive" and whitelist:
        hit.whitelisted = True
        s.add(SanctionsWhitelist(id=uuid7(), company_id=hit.company_id, name=hit.matched_text, entry_id=hit.entry_id, reason=reason, created_by=ctx.user_id))
    if hit.object_type == "payment":
        p = await s.get(Payment, hit.object_id)
        if p is not None:
            if decision == "true_positive":
                p.hold_type = "sanctions"
                if p.status == "ON_HOLD":
                    await sm.transition(s, p, "REJECTED_BY_BANK", ctx.user.display_name, "Rejected by compliance.", {"sanctions": hit.entry_name})
            else:
                open_left = await s.scalar(select(ScreeningHit.id).where(ScreeningHit.object_id == p.id, ScreeningHit.status == "open", ScreeningHit.id != hit.id).limit(1))
                if p.status == "ON_HOLD" and p.hold_type == "sanctions" and not open_left:
                    await sm.transition(s, p, "SCREENING", ctx.user.display_name, "Compliance released the hold.", {"hit": hit.id})
                    p.hold_type = None
                    await pay.screen_and_send(s, p, None)
    elif hit.object_type == "payee":
        py = await s.get(Payee, hit.object_id)
        if py is not None:
            py.screening_status = "blocked" if decision == "true_positive" else "cleared"
            if decision == "true_positive":
                py.status = "frozen"
    await audit(s, ctx, f"sanctions.{decision}", hit.object_type, hit.object_id, after={"hit": hit.id, "entry": hit.entry_name, "reason": reason, "whitelist": whitelist})
    return hit
