"""Onboarding and KYB logic (SAM-141..154). Routers call these; every state change is audited (which also publishes the business event)."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.config import settings
from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.comms import DevOutbox
from app.models.identity import Bank, Company
from app.models.onboarding import BeneficialOwner, EsignEnvelope, KybCheck, OnboardingCase, OnboardingDocument, OnboardingStageEvent, SanctionsHit
from app.onboarding import providers

HERE = Path(__file__).parent
ENTITY_TYPES = ("llc", "corporation", "partnership", "sole_proprietor", "nonprofit")
INDUSTRIES = ("cash_intensive", "money_services", "crypto", "gambling", "cannabis_adjacent", "precious_metals", "professional_services", "retail", "manufacturing", "technology", "healthcare", "nonprofit", "other")
PRODUCTS = ("ach_origination", "wire", "positive_pay", "lockbox", "remote_deposit", "virtual_accounts", "sweeps", "api_access")


@lru_cache(maxsize=None)
def _yaml(name: str) -> dict:
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8")) or {}


def stages() -> list[dict]:
    return _yaml("stages.yaml")["stages"]


def stage_ids() -> list[str]:
    return [s["id"] for s in stages()]


def validate_catalogues() -> list[str]:
    bad = []
    ids = stage_ids()
    sla = _yaml("onboarding_sla.yaml")
    for st in ids:
        if st not in sla["default_hours"]:
            bad.append(f"Stage {st} has no SLA target.")
    for seg, over in (sla.get("by_segment") or {}).items():
        for st in over:
            if st not in ids:
                bad.append(f"SLA for segment {seg} names an unknown stage {st}.")
    return bad


# ---- application --------------------------------------------------------------------------------------------------------------------------
REQUIRED_FIELDS = ("legal_name", "ein", "entity_type", "state", "address", "industry", "contact_name", "contact_email", "contact_phone")


def validate_application(a: dict) -> dict:
    missing = [f for f in REQUIRED_FIELDS if not str(a.get(f) or "").strip()]
    if missing:
        raise AppError("VALIDATION_ERROR", "Please fill in: " + ", ".join(m.replace("_", " ") for m in missing) + ".")
    if a["entity_type"] not in ENTITY_TYPES:
        raise AppError("VALIDATION_ERROR", "Choose the entity type from the list.")
    if a["industry"] not in INDUSTRIES:
        raise AppError("VALIDATION_ERROR", "Choose the industry from the list.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a["contact_email"]):
        raise AppError("VALIDATION_ERROR", "Enter a valid email address.")
    out = {k: a.get(k) for k in (*REQUIRED_FIELDS, "website", "products", "monthly_volumes", "trade_names", "signers")}
    out["ein"] = re.sub(r"\D", "", a["ein"])
    out["state"] = a["state"].upper()[:2]
    out["products"] = [p for p in (a.get("products") or []) if p in PRODUCTS]
    return out


def _segment_for(a: dict) -> str:
    vol = sum(float(v or 0) for v in (a.get("monthly_volumes") or {}).values()) if isinstance(a.get("monthly_volumes"), dict) else 0
    return "corporate" if vol >= 5_000_000 else "small_business"


async def create_case(s: AsyncSession, ctx, application: dict, channel: str = "self") -> tuple[OnboardingCase, str]:
    a = validate_application(application)
    code = f"{secrets.randbelow(10**6):06d}-{secrets.token_hex(3)}"
    ref = "ONB-" + secrets.token_hex(3).upper()
    bank = await s.scalar(select(Bank).limit(1))
    short = "P" + uuid7().replace("-", "")[-10:].upper()
    co = Company(id=uuid7(), bank_id=bank.id, name=a["legal_name"], short_code=short, segment=_segment_for(a), status="onboarding", status_reason="Application received")
    s.add(co)
    case = OnboardingCase(id=uuid7(), company_id=co.id, channel=channel, reference=ref, stage="application", segment=co.segment, application_json=a,
                          contact_verified_json={"email": False, "phone": False}, access_hash=hashlib.sha256(code.encode()).hexdigest(),
                          next_step_text=_text("application"), owner_id=getattr(ctx, "user_id", None) if ctx else None)
    s.add(case)
    await s.flush()
    await _enter(s, case, "application", ctx)
    await audit(s, ctx, "onboarding.case_created", "onboarding_case", case.id, after={"reference": ref, "channel": channel, "name": a["legal_name"]}, company_id=co.id, actor_type="client" if channel == "self" else None)
    return case, code


def check_access(case: OnboardingCase, code: str | None) -> None:
    if not code or hashlib.sha256(code.encode()).hexdigest() != (case.access_hash or ""):
        raise AppError("FORBIDDEN", "That reference or access code is not right.", status=403)


def _text(stage: str) -> str:
    return next(x["applicant_text"] for x in stages() if x["id"] == stage)


# ---- contact verification (SAM-141) -------------------------------------------------------------------------------------------------------
async def send_contact_code(s: AsyncSession, case: OnboardingCase, channel: str) -> None:
    if channel not in ("email", "phone"):
        raise AppError("VALIDATION_ERROR", "Choose email or phone.")
    a = case.application_json
    code = _code_for(case, channel)
    s.add(DevOutbox(id=uuid7(), channel="email" if channel == "email" else "sms", to_addr=a["contact_email"] if channel == "email" else a["contact_phone"],
                    subject="Your verification code" if channel == "email" else None, body=f"Your verification code is {code}. It works once.", company_id=case.company_id))


def _code_for(case: OnboardingCase, channel: str) -> str:
    """A six-digit code derived from the case and channel, so it can be checked without storing it (dev only; a real provider would store a hash with an expiry)."""
    return f"{int(hashlib.sha256((case.id + channel + settings.secret_key).encode()).hexdigest()[:8], 16) % 10**6:06d}"


async def verify_contact(s: AsyncSession, case: OnboardingCase, channel: str, code: str) -> None:
    if code != _code_for(case, channel):
        raise AppError("VALIDATION_ERROR", "That code is not right. Check the latest message or ask for a new one.")
    v = dict(case.contact_verified_json or {})
    v[channel] = True
    case.contact_verified_json = v
    await audit(s, None, "onboarding.contact_verified", "onboarding_case", case.id, after={"channel": channel}, company_id=case.company_id, actor_type="client")


# ---- stages and SLA (SAM-142, SAM-150) ----------------------------------------------------------------------------------------------------
def sla_hours(segment: str, stage: str) -> float:
    cfg = _yaml("onboarding_sla.yaml")
    return float((cfg.get("by_segment", {}).get(segment, {}) or {}).get(stage, cfg["default_hours"][stage]))


async def _enter(s: AsyncSession, case: OnboardingCase, stage: str, ctx=None, note: str | None = None) -> None:  # noqa: ANN001
    case.stage = stage
    case.next_step_text = _text(stage)
    sla = dict(case.sla_json or {})
    sla[stage] = {"started_at": utcnow().isoformat(), "paused_ms": 0, "paused_since": None, "target_hours": sla_hours(case.segment, stage), "breached_at": None}
    if next(x for x in stages() if x["id"] == stage)["owner"] == "applicant":
        sla[stage]["paused_since"] = utcnow().isoformat()  # waiting on the client: the clock is paused (SAM-150)
    case.sla_json = sla
    s.add(OnboardingStageEvent(id=uuid7(), case_id=case.id, stage=stage, event="entered", actor_id=getattr(ctx, "user_id", None) if ctx else None, note=note))


def sla_state(case: OnboardingCase, now=None) -> dict:  # noqa: ANN001
    """Elapsed working time against target for the current stage. Paused time is not counted. State is ok, amber (75 percent) or red (breached)."""
    now = now or utcnow()
    cur = (case.sla_json or {}).get(case.stage)
    if not cur:
        return {"state": "ok", "elapsed_hours": 0.0, "target_hours": 0.0, "paused": False}
    from datetime import datetime

    start = datetime.fromisoformat(cur["started_at"])
    paused_ms = float(cur.get("paused_ms") or 0)
    if cur.get("paused_since"):
        paused_ms += (now - datetime.fromisoformat(cur["paused_since"])).total_seconds() * 1000
    elapsed = max(0.0, ((now - start).total_seconds() * 1000 - paused_ms) / 3_600_000)
    target = float(cur["target_hours"])
    st = "red" if elapsed > target else "amber" if elapsed >= target * float(_yaml("onboarding_sla.yaml")["amber_at"]) else "ok"
    return {"state": st, "elapsed_hours": round(elapsed, 2), "target_hours": target, "paused": bool(cur.get("paused_since"))}


async def complete_stage(s: AsyncSession, case: OnboardingCase, ctx, note: str | None = None) -> None:  # noqa: ANN001
    ids = stage_ids()
    if case.status in ("declined", "activated"):
        raise AppError("CONFLICT", "This case is closed.")
    blockers = await stage_blockers(s, case, case.stage)
    if blockers:
        raise AppError("CONFLICT", "This stage cannot finish yet: " + "; ".join(blockers) + ".")
    s.add(OnboardingStageEvent(id=uuid7(), case_id=case.id, stage=case.stage, event="completed", actor_id=getattr(ctx, "user_id", None) if ctx else None, note=note))
    i = ids.index(case.stage)
    await audit(s, ctx, "onboarding.stage_completed", "onboarding_case", case.id, after={"stage": case.stage}, company_id=case.company_id)
    if i + 1 < len(ids):
        await _enter(s, case, ids[i + 1], ctx)
        if ids[i + 1] == "documents":
            await build_checklist(s, case)
        if ids[i + 1] == "setup":
            await setup_tasks(s, case, ctx)


async def stage_blockers(s: AsyncSession, case: OnboardingCase, stage: str) -> list[str]:
    """Plain reasons a stage cannot be completed. A waived stage has no blockers."""
    if any(w["stage"] == stage for w in case.waivers_json or []):
        return []
    out: list[str] = []
    if stage == "application":
        v = case.contact_verified_json or {}
        if not (v.get("email") and v.get("phone")):
            out.append("email and phone are not both verified")
    elif stage == "identity_kyb":
        k = await kyb_summary(s, case)
        if not k["complete"]:
            out.append("the KYB checks have not all been run")
        out += k["blockers"]
    elif stage == "documents":
        docs = (await s.scalars(select(OnboardingDocument).where(OnboardingDocument.case_id == case.id, OnboardingDocument.required.is_(True)))).all()
        open_ = [d.label for d in docs if d.status not in ("accepted", "waived")]
        if open_:
            out.append(f"{len(open_)} required document(s) are not accepted yet")
    elif stage == "approval":
        if case.risk_rating == "high" and not any(n.get("kind") == "edd_sign_off" for n in case.notes_json or []):
            out.append("high risk needs a compliance sign-off")
    elif stage == "agreements":
        env = (await s.scalars(select(EsignEnvelope).where(EsignEnvelope.case_id == case.id))).all()
        if not env or any(e.status != "signed" for e in env):
            out.append("agreements are not all signed")
    return out


async def waive_stage(s: AsyncSession, case: OnboardingCase, ctx, stage: str, reason: str) -> None:  # noqa: ANN001
    spec = next((x for x in stages() if x["id"] == stage), None)
    if not spec or not spec["waivable"]:
        raise AppError("CONFLICT", "This stage cannot be waived.")
    if len((reason or "").strip()) < 10:
        raise AppError("VALIDATION_ERROR", "Say why in at least a short sentence.")
    case.waivers_json = [*(case.waivers_json or []), {"stage": stage, "by": getattr(ctx, "user_id", None), "reason": reason, "at": utcnow().isoformat()}]
    s.add(OnboardingStageEvent(id=uuid7(), case_id=case.id, stage=stage, event="waived", actor_id=getattr(ctx, "user_id", None), note=reason[:300]))
    await audit(s, ctx, "onboarding.stage_waived", "onboarding_case", case.id, after={"stage": stage}, reason=reason, company_id=case.company_id)


# ---- KYB (SAM-143..147) ------------------------------------------------------------------------------------------------------------------
async def _latest(s: AsyncSession, case_id: str) -> dict[str, KybCheck]:
    rows = (await s.scalars(select(KybCheck).where(KybCheck.case_id == case_id).order_by(KybCheck.created_at, KybCheck.id))).all()
    return {r.type: r for r in rows}


async def run_registry(s: AsyncSession, case: OnboardingCase, ctx) -> KybCheck:  # noqa: ANN001
    a = case.application_json
    r = providers.registry_lookup(a["legal_name"], a["state"])
    flags = []
    status = "passed"
    if not r["found"]:
        status, flags = "failed", ["not_found"]
    else:
        if r["status"] != "active":
            status, flags = "failed", ["registry_not_active"]
        if not providers.name_matches(a["legal_name"], r["registered_name"]):
            status = "review" if status == "passed" else status
            flags.append("registry_name_mismatch")
        if (utcnow().date() - __import__("datetime").date.fromisoformat(r["formation_date"])).days < 365:
            flags.append("registry_young_entity")
    c = KybCheck(id=uuid7(), case_id=case.id, type="registry", status=status, request_json={"name": a["legal_name"], "state": a["state"]}, result_json={**r, "flags": flags})
    s.add(c)
    await audit(s, ctx, "kyb.registry_checked", "onboarding_case", case.id, after={"status": status, "flags": flags}, company_id=case.company_id)
    return c


async def add_owner(s: AsyncSession, case: OnboardingCase, ctx, body: dict) -> BeneficialOwner:  # noqa: ANN001
    pct = int(body.get("ownership_pct") or 0)
    if not body.get("name") or not (0 <= pct <= 100):
        raise AppError("VALIDATION_ERROR", "Give the owner's name and an ownership percentage from 0 to 100.")
    idn = re.sub(r"\D", "", str(body.get("id_number") or ""))
    o = BeneficialOwner(id=uuid7(), case_id=case.id, name=body["name"], dob_enc=security.encrypt(body["dob"]) if body.get("dob") else None,
                        id_number_enc=security.encrypt(idn) if idn else None, id_last4=idn[-4:] if idn else None, country=(body.get("country") or "US").upper()[:2],
                        ownership_pct=pct, is_control_person=bool(body.get("is_control_person")))
    s.add(o)
    await audit(s, ctx, "onboarding.owner_added", "onboarding_case", case.id, after={"owner": o.name, "pct": pct, "control": o.is_control_person}, company_id=case.company_id, actor_type=None if ctx else "client")
    return o


def owner_view(o: BeneficialOwner) -> dict:
    return {"id": o.id, "name": o.name, "ownership_pct": o.ownership_pct, "is_control_person": o.is_control_person, "country": o.country, "id_number": ("****" + o.id_last4) if o.id_last4 else None, "dob": "on file" if o.dob_enc else None}


async def run_ownership(s: AsyncSession, case: OnboardingCase, ctx) -> KybCheck:  # noqa: ANN001
    a = case.application_json
    owners = (await s.scalars(select(BeneficialOwner).where(BeneficialOwner.case_id == case.id))).all()
    prov = providers.ownership_lookup(a["legal_name"], a["state"])
    flags: list[str] = []
    big = [o for o in owners if o.ownership_pct >= 25]
    if not big or not any(o.is_control_person for o in owners):
        flags.append("ownership_missing")
    else:
        declared = {providers.norm(o.name) for o in big}
        known = {providers.norm(p["name"]) for p in prov["owners"] if p["pct"] >= 25}
        if known and not any(d in known or any(providers.name_matches(d, k) for k in known) for d in declared):
            flags.append("ownership_inconsistent")
        if sum(o.ownership_pct for o in owners if not o.is_control_person or o.ownership_pct) > 100:
            flags.append("ownership_inconsistent")
    if any(o.country != "US" for o in owners):
        flags.append("foreign_owner")
    blocking = {"ownership_missing", "ownership_inconsistent"} & set(flags)
    c = KybCheck(id=uuid7(), case_id=case.id, type="ownership", status="review" if blocking else "passed", request_json={"owners": len(owners)}, result_json={"provider": prov, "flags": flags})
    s.add(c)
    await audit(s, ctx, "kyb.ownership_checked", "onboarding_case", case.id, after={"status": c.status, "flags": flags}, company_id=case.company_id)
    return c


async def run_sanctions(s: AsyncSession, case: OnboardingCase, ctx) -> KybCheck:  # noqa: ANN001
    a = case.application_json
    parties = [(a["legal_name"], "business", None, "US")] + [(t, "trade_name", None, "US") for t in a.get("trade_names") or []]
    for o in (await s.scalars(select(BeneficialOwner).where(BeneficialOwner.case_id == case.id))).all():
        parties.append((o.name, "control" if o.is_control_person else "owner", security.decrypt(o.dob_enc) if o.dob_enc else None, o.country))
    parties += [(sg.get("name"), "signer", sg.get("dob"), sg.get("country") or "US") for sg in a.get("signers") or [] if sg.get("name")]
    existing = {(h.party, h.list_entry): h for h in (await s.scalars(select(SanctionsHit).where(SanctionsHit.case_id == case.id))).all()}
    new_hits = 0
    for name, role, dob, country in parties:
        for h in providers.sanctions_screen(name, dob, country):
            if (name, h["list_entry"]) in existing:
                continue
            s.add(SanctionsHit(id=uuid7(), case_id=case.id, party=name, party_role=role, list_entry=h["list_entry"], score=h["score"]))
            new_hits += 1
    await s.flush()
    hits = (await s.scalars(select(SanctionsHit).where(SanctionsHit.case_id == case.id))).all()
    open_ = [h for h in hits if h.status == "open"]
    c = KybCheck(id=uuid7(), case_id=case.id, type="sanctions", status="review" if open_ else "passed", request_json={"parties": len(parties)},
                 result_json={"screened": len(parties), "new_hits": new_hits, "open": len(open_), "flags": ["sanctions_open_hit"] if open_ else (["sanctions_cleared_hit"] if hits else [])})
    s.add(c)
    await audit(s, ctx, "kyb.sanctions_screened", "onboarding_case", case.id, after={"screened": len(parties), "open": len(open_)}, company_id=case.company_id)
    return c


async def dispose_hit(s: AsyncSession, case: OnboardingCase, ctx, hit_id: str, decision: str, reason: str) -> SanctionsHit:  # noqa: ANN001
    h = await s.scalar(select(SanctionsHit).where(SanctionsHit.id == hit_id, SanctionsHit.case_id == case.id))
    if not h:
        raise AppError("NOT_FOUND", "Hit not found.")
    if decision not in ("cleared", "confirmed") or len((reason or "").strip()) < 10:
        raise AppError("VALIDATION_ERROR", "Choose cleared or confirmed and say why in a short sentence.")
    h.status, h.disposition_by, h.disposition_reason = decision, ctx.user_id, reason[:300]
    await audit(s, ctx, "sanctions.onboarding_hit_" + decision, "sanctions_hit", h.id, after={"party": h.party, "entry": h.list_entry}, reason=reason, company_id=case.company_id)
    if decision == "confirmed":
        case.status = "declined"
        s.add(OnboardingStageEvent(id=uuid7(), case_id=case.id, stage=case.stage, event="declined", actor_id=ctx.user_id, note="Confirmed sanctions match"))
    return h


async def run_tin(s: AsyncSession, case: OnboardingCase, ctx) -> KybCheck:  # noqa: ANN001
    a = case.application_json
    res = providers.tin_match(a["legal_name"], a["ein"])
    flag = {"no_match": "tin_no_match", "not_issued": "tin_not_issued", "invalid": "tin_invalid"}.get(res)
    c = KybCheck(id=uuid7(), case_id=case.id, type="tin", status="passed" if res == "match" else "failed", request_json={"ein_last4": a["ein"][-4:]}, result_json={"result": res, "flags": [flag] if flag else []})
    s.add(c)
    await audit(s, ctx, "kyb.tin_checked", "onboarding_case", case.id, after={"result": res}, company_id=case.company_id)
    return c


KYB_TYPES = ("registry", "ownership", "sanctions", "tin")


async def kyb_summary(s: AsyncSession, case: OnboardingCase) -> dict:
    """SAM-147: combine the latest check of each type and the industry into a rating with reasons. Blockers are plain sentences."""
    rules = _yaml("kyb_rules.yaml")
    latest = await _latest(s, case.id)
    pts = rules["points"]
    score, reasons, flags = 0, [], []
    ind = case.application_json.get("industry", "other")
    ip = int(rules["industry_risk"].get(ind, 10))
    score += ip
    if ip >= 20:
        reasons.append({"text": f"Industry ({ind.replace('_', ' ')}) carries higher risk", "points": ip})
    for t in KYB_TYPES:
        for f in (latest[t].result_json.get("flags") or []) if t in latest else []:
            flags.append(f)
            if pts.get(f):
                score += pts[f]
                reasons.append({"text": f.replace("_", " ").capitalize(), "points": pts[f]})
    vol = case.application_json.get("monthly_volumes") or {}
    if isinstance(vol, dict) and sum(float(v or 0) for v in vol.values()) > 5_000_000:
        score += pts["high_volume_expected"]
        reasons.append({"text": "Expected monthly volume above 5 million", "points": pts["high_volume_expected"]})
    rating = "high" if score >= rules["cutoffs"]["high"] else "medium" if score >= rules["cutoffs"]["medium"] else "low"
    words = {"registry_not_active": "The business is not active in the registry", "ownership_missing": "Owners of 25% or more and a control person are needed",
             "sanctions_open_hit": "A sanctions match is waiting for review", "tin_no_match": "The name and EIN do not match", "tin_invalid": "The EIN is not valid", "tin_not_issued": "The EIN has not been issued"}
    blockers = [words[f] for f in dict.fromkeys(flags) if f in rules["blockers"]]
    # an open hit blocks only while it is open; after review the check is re-run and the flag changes to cleared
    waived_blockers = any(w["stage"] == "identity_kyb" for w in case.waivers_json or [])
    return {"complete": all(t in latest for t in KYB_TYPES), "rating": rating, "score": score, "reasons": reasons, "blockers": [] if waived_blockers else blockers,
            "checks": {t: {"status": latest[t].status, "result": latest[t].result_json} for t in latest}}


async def run_all_kyb(s: AsyncSession, case: OnboardingCase, ctx) -> dict:  # noqa: ANN001
    await run_registry(s, case, ctx)
    await run_ownership(s, case, ctx)
    await run_sanctions(s, case, ctx)
    await run_tin(s, case, ctx)
    await s.flush()
    k = await kyb_summary(s, case)
    case.risk_rating, case.risk_reasons_json = k["rating"], k["reasons"]
    await audit(s, ctx, "kyb.decision", "onboarding_case", case.id, after={"rating": k["rating"], "score": k["score"], "blockers": k["blockers"]}, company_id=case.company_id)
    return k


# ---- documents (SAM-148) ----------------------------------------------------------------------------------------------------------------
async def build_checklist(s: AsyncSession, case: OnboardingCase) -> list[OnboardingDocument]:
    rules = _yaml("doc_rules.yaml")
    a = case.application_json
    items: list[dict] = list(rules["base"]) + list(rules["by_entity_type"].get(a["entity_type"], []))
    for p in a.get("products") or []:
        items += rules["by_product"].get(p, [])
    items += rules["by_risk"].get(case.risk_rating or "low", [])
    have = {d.item: d for d in (await s.scalars(select(OnboardingDocument).where(OnboardingDocument.case_id == case.id))).all()}
    out = []
    merged: dict[str, dict] = {}
    for it in items:
        merged[it["id"]] = {**it, "required": it["required"] or merged.get(it["id"], {}).get("required", False)}
    for it in merged.values():
        if it["id"] in have:
            have[it["id"]].required = bool(it["required"])
            out.append(have[it["id"]])
            continue
        d = OnboardingDocument(id=uuid7(), case_id=case.id, item=it["id"], label=it["label"], required=bool(it["required"]))
        s.add(d)
        out.append(d)
    return out


def extract_fields(item: str, filename: str, application: dict) -> tuple[dict, list[str]]:
    """The simulated AGT-19 extraction: reads the filename for a business name and EIN, then flags a mismatch with the application. Filenames like 'w9_Acme_123456789.pdf' work in demos."""
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", filename or "")
    ein = next((m for m in re.findall(r"\d{9}", stem)), None)
    name_part = re.sub(r"\d{9}|_|-", " ", stem).replace(item, " ").strip()
    flags = []
    out = {"ein": ein, "text": name_part}
    if ein and ein != application.get("ein"):
        flags.append("The EIN on the document does not match the application")
    if item == "w9" and name_part and not providers.name_matches(name_part, application["legal_name"]) and not application["legal_name"].lower().startswith(name_part.lower()):
        flags.append("The name on the document does not match the legal name")
    return out, flags


async def upload_document(s: AsyncSession, case: OnboardingCase, doc_id: str, filename: str, ctx=None) -> OnboardingDocument:  # noqa: ANN001
    d = await s.scalar(select(OnboardingDocument).where(OnboardingDocument.id == doc_id, OnboardingDocument.case_id == case.id))
    if not d:
        raise AppError("NOT_FOUND", "That checklist item was not found.")
    if not re.fullmatch(r"[\w .\-()]{1,120}\.(pdf|png|jpg|jpeg)", filename or "", re.I):
        raise AppError("VALIDATION_ERROR", "Upload a PDF, PNG or JPG file with a simple name.")
    d.filename, d.status, d.reason = filename, "uploaded", None
    d.extracted_json, d.flags_json = extract_fields(d.item, filename, case.application_json)
    await audit(s, ctx, "onboarding.document_uploaded", "onboarding_case", case.id, after={"item": d.item, "flags": d.flags_json}, company_id=case.company_id, actor_type=None if ctx else "client")
    return d


async def review_document(s: AsyncSession, case: OnboardingCase, ctx, doc_id: str, decision: str, reason: str | None) -> OnboardingDocument:  # noqa: ANN001
    d = await s.scalar(select(OnboardingDocument).where(OnboardingDocument.id == doc_id, OnboardingDocument.case_id == case.id))
    if not d:
        raise AppError("NOT_FOUND", "That checklist item was not found.")
    if decision not in ("accepted", "rejected", "waived"):
        raise AppError("VALIDATION_ERROR", "Choose accepted, rejected or waived.")
    if decision != "accepted" and len((reason or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Say why, so the applicant knows what to fix.")
    if decision == "accepted" and d.status != "uploaded":
        raise AppError("CONFLICT", "Nothing has been uploaded for this item.")
    d.status, d.reason = decision, (reason or None)
    await audit(s, ctx, "onboarding.document_" + decision, "onboarding_case", case.id, after={"item": d.item}, reason=reason, company_id=case.company_id)
    return d


# ---- agreements and e-sign (SAM-149) -----------------------------------------------------------------------------------------------------
async def send_envelope(s: AsyncSession, case: OnboardingCase, ctx, agreement: str = "Treasury services agreement") -> EsignEnvelope:  # noqa: ANN001
    signers = [{"name": x["name"], "email": x.get("email") or case.application_json["contact_email"], "status": "sent", "at": utcnow().isoformat()} for x in case.application_json.get("signers") or [] if x.get("name")]
    if not signers:
        signers = [{"name": case.application_json["contact_name"], "email": case.application_json["contact_email"], "status": "sent", "at": utcnow().isoformat()}]
    e = EsignEnvelope(id=uuid7(), case_id=case.id, provider_ref="ENV-" + secrets.token_hex(5).upper(), agreement=agreement, signers_json=signers)
    s.add(e)
    for sg in signers:
        s.add(DevOutbox(id=uuid7(), channel="email", to_addr=sg["email"], subject="Please sign: " + agreement, body=f"Hello {sg['name']}, your signing link: /sign/{e.provider_ref}", company_id=case.company_id))
    await audit(s, ctx, "onboarding.envelope_sent", "onboarding_case", case.id, after={"envelope": e.provider_ref, "signers": len(signers)}, company_id=case.company_id)
    return e


async def esign_webhook(s: AsyncSession, provider_ref: str, signer_email: str, status: str) -> EsignEnvelope:
    """Provider callback: sent, viewed, signed or declined for one signer. The envelope is signed when every signer has signed; one decline declines it."""
    if status not in ("viewed", "signed", "declined"):
        raise AppError("VALIDATION_ERROR", "Status must be viewed, signed or declined.")
    e = await s.scalar(select(EsignEnvelope).where(EsignEnvelope.provider_ref == provider_ref))
    if not e:
        raise AppError("NOT_FOUND", "Envelope not found.")
    signers = [dict(x) for x in e.signers_json]
    hit = next((x for x in signers if x["email"].lower() == signer_email.lower()), None)
    if not hit:
        raise AppError("NOT_FOUND", "That signer is not on this envelope.")
    if hit["status"] in ("signed", "declined"):
        return e  # webhooks repeat; the first final status wins
    hit["status"], hit["at"] = status, utcnow().isoformat()
    e.signers_json = signers
    e.status = "declined" if any(x["status"] == "declined" for x in signers) else "signed" if all(x["status"] == "signed" for x in signers) else "viewed" if any(x["status"] in ("viewed", "signed") for x in signers) else "sent"
    if e.status == "signed":
        e.certificate_hash = providers.envelope_certificate(e.provider_ref, signers)
    case = await s.get(OnboardingCase, e.case_id)
    await audit(s, None, "onboarding.envelope_" + status, "onboarding_case", case.id, after={"envelope": e.provider_ref, "signer": signer_email}, company_id=case.company_id, actor_type="system")
    return e


# ---- setup and activation (SAM-152, 153) -------------------------------------------------------------------------------------------------
SETUP_TASKS = ("ARPS account", "PEP+ company ID sync", "Host-to-host folders", "Initial administrators with passkey invitations")


async def setup_tasks(s: AsyncSession, case: OnboardingCase, ctx) -> None:  # noqa: ANN001
    notes = list(case.notes_json or [])
    if not any(n.get("kind") == "setup_tasks" for n in notes):
        notes.append({"kind": "setup_tasks", "tasks": [{"name": t, "done": False} for t in SETUP_TASKS], "at": utcnow().isoformat()})
        case.notes_json = notes
        await audit(s, ctx, "onboarding.setup_generated", "onboarding_case", case.id, after={"tasks": len(SETUP_TASKS)}, company_id=case.company_id)


async def finish_setup_task(s: AsyncSession, case: OnboardingCase, ctx, name: str) -> None:  # noqa: ANN001
    notes = [dict(n) for n in case.notes_json or []]
    n = next((n for n in notes if n.get("kind") == "setup_tasks"), None)
    t = next((t for t in (n or {}).get("tasks", []) if t["name"] == name), None)
    if not t:
        raise AppError("NOT_FOUND", "That setup task does not exist.")
    t["done"] = True
    case.notes_json = notes
    await audit(s, ctx, "onboarding.setup_done", "onboarding_case", case.id, after={"task": name}, company_id=case.company_id)


async def activate(s: AsyncSession, case: OnboardingCase, ctx, can_waive: bool) -> None:  # noqa: ANN001
    """SAM-153: a checker activates the company. Every stage before activation must be complete or waived; the maker of the case cannot be the checker."""
    if case.status != "open":
        raise AppError("CONFLICT", "This case is closed.")
    if case.stage != "activation":
        raise AppError("CONFLICT", "The case is at " + case.stage.replace("_", " ") + ". Finish the earlier stages first.")
    if case.owner_id and case.owner_id == ctx.user_id:
        raise AppError("FORBIDDEN", "A second person must activate this company. Ask a colleague to approve it.", status=403)
    # stages done: every stage event 'completed' or 'waived' for the ones before activation
    done = {e.stage for e in (await s.scalars(select(OnboardingStageEvent).where(OnboardingStageEvent.case_id == case.id, OnboardingStageEvent.event.in_(("completed", "waived"))))).all()}
    missing = [x for x in stage_ids()[:-1] if x not in done]
    if missing:
        raise AppError("CONFLICT", "These stages are not complete: " + ", ".join(m.replace("_", " ") for m in missing) + ".")
    k = await kyb_summary(s, case)
    if any("EIN" in b for b in k["blockers"]):
        raise AppError("CONFLICT", "The EIN does not match, so the company cannot be activated.")
    co = await s.get(Company, case.company_id)
    co.status, co.status_reason, co.risk_rating = "active", None, case.risk_rating
    case.status, case.activated_at = "activated", utcnow()
    s.add(OnboardingStageEvent(id=uuid7(), case_id=case.id, stage="activation", event="completed", actor_id=ctx.user_id))
    await audit(s, ctx, "onboarding.activated", "onboarding_case", case.id, after={"company": co.name}, company_id=co.id)


# ---- views --------------------------------------------------------------------------------------------------------------------------------
def applicant_view(case: OnboardingCase, docs: list[OnboardingDocument]) -> dict:
    """SAM-151: what the applicant may see. Never internal notes, risk rating, risk reasons, sanctions hits or SLA detail."""
    ids = stage_ids()
    cur = ids.index(case.stage)
    return {"reference": case.reference, "status": case.status, "stage": case.stage, "next_step": case.next_step_text,
            "stages": [{"id": x["id"], "label": x["label"], "state": "done" if i < cur or case.status == "activated" else "current" if i == cur else "todo"} for i, x in enumerate(stages())],
            "contact_verified": case.contact_verified_json, "documents": [{"id": d.id, "label": d.label, "required": d.required, "status": d.status, "reason": d.reason, "filename": d.filename} for d in docs]}


def staff_view(case: OnboardingCase) -> dict:
    return {"id": case.id, "reference": case.reference, "company_id": case.company_id, "channel": case.channel, "stage": case.stage, "status": case.status, "segment": case.segment,
            "name": case.application_json.get("legal_name"), "risk_rating": case.risk_rating, "risk_reasons": case.risk_reasons_json, "owner_id": case.owner_id,
            "waivers": case.waivers_json, "sla": sla_state(case), "created_at": case.created_at.isoformat(), "application": {**case.application_json, "ein": "*****" + (case.application_json.get("ein") or "")[-4:]}}
