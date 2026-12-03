"""Retention and legal hold (SPEC_BANK_ADMIN 6.5, SAM-299..301, 303). Rules are config-core objects of kind `retention` laid over the seed; the existing purge jobs (PJ-xx) carry them out;
a real run needs a second person and ends with a signed certificate of destruction."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow
from app.fileops import purge
from app.formats.pdf import Doc, signature
from app.models.bank_admin import ConfigObject
from app.models.fileops import LegalHold
from app.models.gov33 import RetentionHold, RetentionRun
from app.policy import configcore
from app.retention import classes as dc

KIND = "retention"
TRIGGERS = ("created", "account_closed", "relationship_ended")
ACTIONS = ("purge", "anonymise", "archive")
JURISDICTIONS = ("US", "US-STATE", "CA", "EU", "UK")
configcore.register_schema(KIND, {"key": str, "class": str, "jurisdiction": str, "days": int, "trigger": str, "action": str, "purge_jobs": list, "privacy": bool, "note": str})


@lru_cache(maxsize=1)
def seed() -> dict[str, dict]:
    d = yaml.safe_load((Path(__file__).resolve().parent / "rules.yaml").read_text(encoding="utf-8"))
    return {r["key"]: r for r in d["rules"]}


def validate(r: dict) -> dict:
    if dc.classes().get(r.get("class")) is None:
        raise AppError("VALIDATION_ERROR", "Choose a data class from the data map.")
    if r.get("jurisdiction") not in JURISDICTIONS:
        raise AppError("VALIDATION_ERROR", f"A jurisdiction is one of: {', '.join(JURISDICTIONS)}.")
    if r.get("trigger") not in TRIGGERS or r.get("action") not in ACTIONS:
        raise AppError("VALIDATION_ERROR", f"A trigger is one of {', '.join(TRIGGERS)}; an action is one of {', '.join(ACTIONS)}.")
    if not isinstance(r.get("days"), int) or r["days"] < 1:
        raise AppError("VALIDATION_ERROR", "Retention is a whole number of days, at least 1.")
    bad = [j for j in r.get("purge_jobs") or [] if j not in purge.JOBS]
    if bad:
        raise AppError("VALIDATION_ERROR", f"{bad[0]} is not a purge job.")
    return {"purge_jobs": [], "privacy": False, "note": "", **r}


async def rules(s: AsyncSession) -> dict[str, dict]:
    out = {k: dict(v) for k, v in seed().items()}
    versions: dict[str, int] = {}
    for o in (await s.scalars(select(ConfigObject).where(ConfigObject.kind == KIND))).all():
        vs = await configcore.versions(s, KIND, o.key)
        act = next((v for v in vs if v.state == "active"), None)
        if act:
            out[o.key] = {**act.body_json, "key": o.key}
            versions[o.key] = act.n
    for k, r in out.items():
        r["version"] = versions.get(k, 0)
    return out


def effective(rs: dict[str, dict]) -> dict[str, dict]:
    """SAM-299: per class, the longest retention wins. A privacy rule that asks for earlier deletion is shown as a conflict for review, not applied silently."""
    out: dict[str, dict] = {}
    for r in rs.values():
        c = out.setdefault(r["class"], {"class": r["class"], "days": 0, "rules": [], "conflicts": []})
        c["rules"].append(r["key"])
        if not r.get("privacy"):
            c["days"] = max(c["days"], r["days"])
    for r in rs.values():
        if r.get("privacy") and r["days"] < out[r["class"]]["days"]:
            out[r["class"]]["conflicts"].append(f"{r['key']} asks for {r['days']} days; the longest other rule keeps it {out[r['class']]['days']}. A person decides which applies to the field concerned.")
        elif r.get("privacy"):
            out[r["class"]]["days"] = max(out[r["class"]]["days"], r["days"])
    return out


# ---- holds (SAM-300) ------------------------------------------------------------------------------------------------
HOLD_SCOPES = ("company", "account", "user", "case", "data_class")


async def place_hold(s: AsyncSession, ctx, scope_type: str, scope_id: str, reason: str, requester: str, review_date: str) -> RetentionHold:  # noqa: ANN001
    if scope_type not in HOLD_SCOPES:
        raise AppError("VALIDATION_ERROR", f"A hold is on one of: {', '.join(HOLD_SCOPES)}.")
    if scope_type == "data_class" and scope_id not in dc.classes():
        raise AppError("VALIDATION_ERROR", "That data class does not exist.")
    if len(reason.strip()) < 5 or not requester.strip() or len(review_date) != 10:
        raise AppError("VALIDATION_ERROR", "A hold needs a reason, who asked for it, and a review date like 2027-01-31.")
    h = RetentionHold(scope_type=scope_type, scope_id=scope_id, reason=reason, requester=requester, review_date=review_date, placed_by=ctx.user_id)
    s.add(h)
    await s.flush()
    if scope_type in ("company", "account"):  # the file purge jobs read the older legal_hold table, so a company or account hold writes there too
        from app.models.accounts import Account

        cid = scope_id
        aid = None
        if scope_type == "account":
            a = await s.get(Account, scope_id)
            if a is None:
                raise AppError("NOT_FOUND", "That account does not exist.")
            cid, aid = a.company_id, a.id
        lh = LegalHold(company_id=cid, account_id=aid, reason=reason, placed_by=ctx.user_id)
        s.add(lh)
        await s.flush()
        h.legal_hold_id = lh.id
    await audit(s, ctx, "retention.hold_placed", "retention_hold", h.id, after={"scope": scope_type, "id": scope_id, "review": review_date}, reason=reason)
    return h


async def release_hold(s: AsyncSession, ctx, hid: str, reason: str) -> RetentionHold:  # noqa: ANN001
    h = await s.get(RetentionHold, hid)
    if h is None or h.status != "active":
        raise AppError("NOT_FOUND", "There is no active hold with that id.")
    h.status, h.released_by, h.released_at = "released", ctx.user_id, utcnow()
    if h.legal_hold_id and (lh := await s.get(LegalHold, h.legal_hold_id)):
        lh.status, lh.released_at, lh.released_by, lh.release_reason = "released", utcnow(), ctx.user_id, reason
    await audit(s, ctx, "retention.hold_released", "retention_hold", h.id, reason=reason or "Released")
    return h


async def held_classes(s: AsyncSession) -> set[str]:
    return {h.scope_id for h in (await s.scalars(select(RetentionHold).where(RetentionHold.status == "active", RetentionHold.scope_type == "data_class"))).all()}


# ---- runs (SAM-301) -------------------------------------------------------------------------------------------------
async def request_run(s: AsyncSession, ctx, mode: str, classes: list[str] | None = None, trigger: str = "manual") -> RetentionRun:  # noqa: ANN001
    if mode not in ("dry", "real"):
        raise AppError("VALIDATION_ERROR", "A run is dry or real.")
    unknown = [c for c in classes or [] if c not in dc.classes()]
    if unknown:
        raise AppError("VALIDATION_ERROR", f"{unknown[0]} is not a data class.")
    r = RetentionRun(mode=mode, trigger=trigger, requested_by=getattr(ctx, "user_id", None), status="pending_approval" if mode == "real" else "done", rule_versions_json={"classes": classes or []})
    s.add(r)
    await s.flush()
    if mode == "dry":
        await _execute(s, ctx, r)
    else:
        await audit(s, ctx, "retention.run_requested", "retention_run", r.id, after={"classes": classes or "all"}, reason="Real retention run requested; a second person must approve")
    return r


async def approve_run(s: AsyncSession, ctx, rid: str) -> RetentionRun:  # noqa: ANN001
    r = await s.get(RetentionRun, rid)
    if r is None or r.status != "pending_approval":
        raise AppError("NOT_FOUND", "There is no run waiting for approval with that id.")
    if r.requested_by == ctx.user_id:
        raise AppError("FORBIDDEN", "You asked for this run, so someone else has to approve it.")
    r.approved_by = ctx.user_id
    await _execute(s, ctx, r)
    return r


async def _execute(s: AsyncSession, ctx, r: RetentionRun) -> None:  # noqa: ANN001
    rs = await rules(s)
    held = await held_classes(s)
    want = set((r.rule_versions_json or {}).get("classes") or [])
    counts: dict[str, dict] = {}
    skipped: dict[str, str] = {}
    oldest, newest, versions = [], [], {}
    for k, rule in sorted(rs.items()):
        c = rule["class"]
        versions[k] = rule.get("version", 0)
        if want and c not in want:
            continue
        if c in held:
            skipped[c] = "On legal hold. Nothing was touched."
            continue
        if not rule.get("purge_jobs"):
            skipped.setdefault(c, f"{rule['action'].capitalize()} after {rule['days']} days. No automatic job carries this out yet.")
            continue
        for code in rule["purge_jobs"]:
            log = await purge.run(s, code, dry_run=(r.mode == "dry"), user_id=getattr(ctx, "user_id", None), trigger="retention")
            n = {t: v for t, v in (log.counts_json or {}).items() if isinstance(v, int)}
            for tn, v in n.items():
                counts.setdefault(c, {})[tn] = counts.get(c, {}).get(tn, 0) + v
            if log.oldest:
                oldest.append(log.oldest)
            if log.newest:
                newest.append(log.newest)
    r.rule_versions_json, r.counts_json, r.skipped_json = {**versions, "classes": sorted(want)}, counts, skipped
    r.total = sum(v for c in counts.values() for v in c.values())
    r.oldest, r.newest = (min(oldest) if oldest else None), (max(newest) if newest else None)
    r.keys_hash = hashlib.sha256(json.dumps({"counts": counts, "oldest": r.oldest, "newest": r.newest}, sort_keys=True).encode()).hexdigest()
    r.status, r.finished_at = "done", utcnow()
    if r.mode == "real":
        r.signature = signature(f"{r.id}|{r.keys_hash}|{r.total}")
    await audit(s, ctx, "retention.run_done", "retention_run", r.id, after={"mode": r.mode, "total": r.total, "classes": sorted(counts)}, reason=f"Retention run ({r.mode})", actor_type="system" if ctx is None else None)


def certificate(r: RetentionRun, approver: str | None, requester: str | None) -> bytes:
    """SAM-301: the certificate of destruction, signed with the platform key."""
    if r.mode != "real" or r.status != "done":
        raise AppError("INVALID_STATE", "Only a finished real run has a certificate.")
    d = Doc("Certificate of destruction", subtitle=f"Run {r.id}")
    d.kv([("Run", r.id), ("Finished", r.finished_at.isoformat(timespec="seconds") if r.finished_at else ""), ("Records removed", r.total), ("Oldest record", r.oldest or "n/a"), ("Newest record", r.newest or "n/a"),
          ("Requested by", requester or "n/a"), ("Approved by", approver or "n/a"), ("Hash of the removed keys list", r.keys_hash), ("Signature", r.signature)])
    d.h2("Rule versions applied")
    d.table(["Rule", "Version"], [[k, v] for k, v in sorted((r.rule_versions_json or {}).items()) if k != "classes"], widths=[120, 40])
    d.h2("Records removed by data class")
    d.table(["Data class", "Table", "Records"], [[c, t, n] for c, ts in sorted((r.counts_json or {}).items()) for t, n in sorted(ts.items())], widths=[70, 80, 30])
    d.para("This certificate lists what the platform removed under its retention rules. Anything on legal hold was left untouched.")
    return d.output_bytes()


# ---- data map (SAM-303) ---------------------------------------------------------------------------------------------
async def data_map(s: AsyncSession) -> list[dict]:
    from app.models.base import Base

    rs = effective(await rules(s))
    held = await held_classes(s)
    out = []
    for c in dc.catalogue()["classes"]:
        tabs = dc.tables_of(c["id"])
        n = 0
        for t in tabs:
            n += int(await s.scalar(select(func.count()).select_from(Base.metadata.tables[t])) or 0)
        e = rs.get(c["id"])
        out.append({"id": c["id"], "label": c["label"], "sensitivity": c["sensitivity"], "tables": tabs, "events": sorted(k for k, v in dc.catalogue()["events"].items() if v == c["id"]),
                    "records": n, "retention_days": e["days"] if e else None, "rules": e["rules"] if e else [], "conflicts": e["conflicts"] if e else [], "on_hold": c["id"] in held})
    return out
