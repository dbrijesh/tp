"""RiskPort (SAM-130..132): named scorers defined in YAML. Every score is explainable: a list of reasons with weights, and the scorer version that produced it.

A scorer is a feature list. Each feature has a plain-words label, a condition over typed facts (the same condition language as the policy core) and a weight. The score is the sum of the
weights of the features that matched, capped at 100. Features whose facts are missing do not match and are listed as `unknown` so a reader can see what was not checked."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.types import utcnow, uuid7
from app.models.bank_admin import ModelInventory, RiskScore
from app.policy.core import _check_cond, matches

DIR = Path(__file__).with_name("scorers")
SCORERS = ("session", "admin_change", "payee_change", "payment", "client_health")
BANDS = ("low", "medium", "high", "critical")


@lru_cache(maxsize=1)
def registry() -> dict[str, dict]:
    return {d["scorer"]: d for d in (yaml.safe_load(f.read_text(encoding="utf-8")) for f in sorted(DIR.glob("*.yaml")))}


def validate() -> list[str]:
    bad: list[str] = []
    reg = registry()
    for name in SCORERS:
        if name not in reg:
            bad.append(f"The {name} scorer is missing from app/risk/scorers.")
    for name, d in reg.items():
        b = d.get("bands", {})
        if not (b.get("medium", 0) < b.get("high", 0) < b.get("critical", 0)):
            bad.append(f"The {name} scorer needs band cut-offs that rise: medium < high < critical.")
        ids: set[str] = set()
        for f in d.get("features", []):
            if f["id"] in ids:
                bad.append(f"The {name} scorer uses the feature id {f['id']} twice.")
            ids.add(f["id"])
            if not isinstance(f.get("weight"), int) or not 0 < f["weight"] <= 100:
                bad.append(f"{name}.{f['id']}: weight must be a whole number from 1 to 100.")
            bad += [f"{name}.{f['id']}: {p}" for p in _check_cond(f.get("when"))]
    return bad


def band_of(scorer: str, score: int) -> str:
    b = registry()[scorer]["bands"]
    return "critical" if score >= b["critical"] else "high" if score >= b["high"] else "medium" if score >= b["medium"] else "low"


def score(scorer: str, facts: dict) -> dict:
    """Pure function: {score 0-100, band, reasons[], unknown[], model_version}. No database access, so it is cheap enough to call inline (target under 20 ms including a policy decision)."""
    d = registry()[scorer]
    total, reasons, unknown = 0, [], set()
    for f in d["features"]:
        missing: set[str] = set()
        if matches(f.get("when"), facts, missing):
            total += f["weight"]
            reasons.append({"id": f["id"], "label": f["label"], "weight": f["weight"]})
        unknown |= missing
    total = min(total, 100)
    return {"scorer": scorer, "score": total, "band": band_of(scorer, total), "reasons": sorted(reasons, key=lambda r: -r["weight"]), "unknown": sorted(unknown), "model_version": f"{scorer}-v{d['version']}"}


async def record(s: AsyncSession, scorer: str, subject_type: str, subject_id: str, facts: dict) -> dict:
    """Score and keep the result (risk_score table) so a timeline or a case can show how a decision was reached."""
    r = score(scorer, facts)
    s.add(RiskScore(id=uuid7(), scorer=scorer, subject_type=subject_type, subject_id=str(subject_id), score=r["score"], band=r["band"], reasons_json=r["reasons"], model_version=r["model_version"], at=utcnow()))
    return r


async def seed_inventory(s: AsyncSession) -> int:
    """SAM-132: every scorer version is registered in the model inventory, so model risk governance covers rules-based scorers as well as agents."""
    from sqlalchemy import select

    n = 0
    for name, d in registry().items():
        have = await s.scalar(select(ModelInventory.id).where(ModelInventory.kind == "scorer", ModelInventory.key == name, ModelInventory.version == d["version"]))
        if have:
            continue
        s.add(ModelInventory(id=uuid7(), kind="scorer", key=name, version=d["version"], purpose=d.get("purpose", ""), owner="Bank admin product team",
                             inputs_json=sorted({c["fact"] for f in d["features"] for c in _leaves(f.get("when"))}), validated_on=utcnow().date().isoformat(), approved_by="Model risk (demo)", status="approved"))
        n += 1
    return n


def _leaves(c: dict | None) -> list[dict]:
    if not c:
        return []
    for k in ("all", "any"):
        if k in c:
            return [x for sub in c[k] for x in _leaves(sub)]
    if "not" in c:
        return _leaves(c["not"])
    return [c]
