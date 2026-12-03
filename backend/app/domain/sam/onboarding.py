"""Onboarding API (SPEC_BANK_ADMIN 3.1). Applicants use /auth/onboard (public prefix, access code per case); staff use /sam/onboarding with permissions."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import APIRouter, Body, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, require_bo
from app.core.errors import AppError
from app.models.comms import DevOutbox
from app.models.onboarding import BeneficialOwner, EsignEnvelope, OnboardingCase, OnboardingDocument, OnboardingStageEvent, SanctionsHit
from app.onboarding import providers, service as svc

router = APIRouter(tags=["sam-onboarding"])


async def _case_by_ref(s: AsyncSession, ref: str) -> OnboardingCase:
    c = await s.scalar(select(OnboardingCase).where(OnboardingCase.reference == ref.upper()))
    if not c:  # the same answer for an unknown reference and a wrong code, so references cannot be probed
        raise AppError("FORBIDDEN", "That reference or access code is not right.", status=403)
    return c


async def _case(s: AsyncSession, cid: str) -> OnboardingCase:
    c = await s.get(OnboardingCase, cid)
    if not c:
        raise AppError("NOT_FOUND", "Case not found.")
    return c


async def _docs(s: AsyncSession, cid: str) -> list[OnboardingDocument]:
    return list((await s.scalars(select(OnboardingDocument).where(OnboardingDocument.case_id == cid).order_by(OnboardingDocument.created_at, OnboardingDocument.id))).all())


# ===================================================================== applicant (SAM-141, 151)
@router.post("/auth/onboard/start")
async def applicant_start(body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    case, code = await svc.create_case(db, None, body, "self")
    await svc.send_contact_code(db, case, "email")
    await svc.send_contact_code(db, case, "phone")
    return {"reference": case.reference, "access_code": code, "message": "We sent a code to your email and phone. Keep this access code: you need it to come back."}


@router.post("/auth/onboard/{ref}/code")
async def applicant_resend(ref: str, body: dict = Body(...), x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    await svc.send_contact_code(db, case, body.get("channel", ""))
    return {"sent": True}


@router.post("/auth/onboard/{ref}/verify")
async def applicant_verify(ref: str, body: dict = Body(...), x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    await svc.verify_contact(db, case, body.get("channel", ""), str(body.get("code", "")))
    return {"contact_verified": case.contact_verified_json}


@router.get("/auth/onboard/{ref}")
async def applicant_status(ref: str, x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db_read)):
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    return svc.applicant_view(case, await _docs(db, case.id))


@router.post("/auth/onboard/{ref}/owners")
async def applicant_add_owner(ref: str, body: dict = Body(...), x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    return svc.owner_view(await svc.add_owner(db, case, None, body))


@router.post("/auth/onboard/{ref}/submit")
async def applicant_submit(ref: str, x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    """Finishes the application stage and starts the KYB checks. The applicant sees only the stage change."""
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    if case.stage != "application":
        raise AppError("CONFLICT", "Your application has already been submitted.")
    await svc.complete_stage(db, case, None)
    await svc.run_all_kyb(db, case, None)
    return svc.applicant_view(case, await _docs(db, case.id))


@router.post("/auth/onboard/{ref}/documents/{doc_id}/upload")
async def applicant_upload(ref: str, doc_id: str, body: dict = Body(...), x_applicant_code: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case_by_ref(db, ref)
    svc.check_access(case, x_applicant_code)
    d = await svc.upload_document(db, case, doc_id, body.get("filename", ""))
    return {"id": d.id, "status": d.status}


@router.post("/auth/onboard/webhook/esign")
async def esign_webhook(request: Request, x_signature: str | None = Header(None), db: AsyncSession = Depends(get_db, scope="function")):
    """Provider callback (FI-150). The body is signed with HMAC-SHA256 over the raw bytes; anything unsigned is refused."""
    raw = await request.body()
    want = hmac.new(settings.secret_key.encode(), raw, hashlib.sha256).hexdigest()
    if not x_signature or not hmac.compare_digest(want, x_signature):
        raise AppError("FORBIDDEN", "The signature is not valid.", status=403)
    import json

    b = json.loads(raw or b"{}")
    e = await svc.esign_webhook(db, b.get("envelope", ""), b.get("signer", ""), b.get("status", ""))
    return {"status": e.status}


# ===================================================================== staff (SAM-142..154)
@router.get("/sam/onboarding/cases")
async def list_cases(status: str | None = None, stage: str | None = None, ctx: Ctx = Depends(require_bo("bo.onboarding.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(OnboardingCase).order_by(OnboardingCase.created_at.desc()).limit(200)
    if status:
        q = q.where(OnboardingCase.status == status)
    if stage:
        q = q.where(OnboardingCase.stage == stage)
    return {"items": [svc.staff_view(c) for c in (await db.scalars(q)).all()], "stages": [{"id": x["id"], "label": x["label"]} for x in svc.stages()]}


@router.post("/sam/onboarding/cases")
async def start_case(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    case, code = await svc.create_case(db, ctx, body, "bank")
    case.owner_id = ctx.user_id
    await svc.send_contact_code(db, case, "email")
    await svc.send_contact_code(db, case, "phone")
    return {**svc.staff_view(case), "access_code": code}


@router.get("/sam/onboarding/cases/{cid}")
async def case_detail(cid: str, ctx: Ctx = Depends(require_bo("bo.onboarding.view")), db: AsyncSession = Depends(get_db_read)):
    case = await _case(db, cid)
    k = await svc.kyb_summary(db, case)
    owners = (await db.scalars(select(BeneficialOwner).where(BeneficialOwner.case_id == cid))).all()
    hits = (await db.scalars(select(SanctionsHit).where(SanctionsHit.case_id == cid))).all()
    envs = (await db.scalars(select(EsignEnvelope).where(EsignEnvelope.case_id == cid))).all()
    evs = (await db.scalars(select(OnboardingStageEvent).where(OnboardingStageEvent.case_id == cid).order_by(OnboardingStageEvent.at, OnboardingStageEvent.id))).all()
    return {**svc.staff_view(case), "kyb": k, "owners": [svc.owner_view(o) for o in owners],
            "hits": [{"id": h.id, "party": h.party, "role": h.party_role, "entry": h.list_entry, "score": h.score, "status": h.status, "reason": h.disposition_reason} for h in hits],
            "documents": [{"id": d.id, "item": d.item, "label": d.label, "required": d.required, "status": d.status, "reason": d.reason, "filename": d.filename, "flags": d.flags_json, "extracted": d.extracted_json} for d in await _docs(db, cid)],
            "envelopes": [{"ref": e.provider_ref, "agreement": e.agreement, "status": e.status, "signers": e.signers_json, "certificate": e.certificate_hash} for e in envs],
            "events": [{"stage": e.stage, "event": e.event, "at": e.at.isoformat(), "note": e.note} for e in evs],
            "setup": next((n for n in case.notes_json or [] if n.get("kind") == "setup_tasks"), None), "notes": [n for n in case.notes_json or [] if n.get("kind") == "note"],
            "blockers": await svc.stage_blockers(db, case, case.stage), "applicant_view": svc.applicant_view(case, await _docs(db, cid))}


@router.post("/sam/onboarding/cases/{cid}/kyb/run")
async def run_kyb(cid: str, ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case(db, cid)
    return await svc.run_all_kyb(db, case, ctx)


@router.get("/sam/onboarding/registry")
async def registry_lookup(name: str, state: str, file_number: str | None = None, ctx: Ctx = Depends(require_bo("bo.onboarding.view"))):
    """SAM-143: look the business up in the simulated registry."""
    return providers.registry_lookup(name, state, file_number)


@router.post("/sam/onboarding/cases/{cid}/owners")
async def staff_add_owner(cid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    return svc.owner_view(await svc.add_owner(db, await _case(db, cid), ctx, body))


@router.post("/sam/onboarding/cases/{cid}/hits/{hid}")
async def dispose_hit(cid: str, hid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-145: compliance clears or confirms a sanctions hit. Confirming declines the case; clearing re-runs the screen so the block lifts."""
    case = await _case(db, cid)
    await svc.dispose_hit(db, case, ctx, hid, body.get("decision", ""), body.get("reason", ""))
    if body.get("decision") == "cleared":
        await svc.run_sanctions(db, case, ctx)
        await db.flush()
        k = await svc.kyb_summary(db, case)
        case.risk_rating, case.risk_reasons_json = k["rating"], k["reasons"]
    return {"status": case.status, "risk_rating": case.risk_rating}


@router.post("/sam/onboarding/cases/{cid}/documents/{did}")
async def review_doc(cid: str, did: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    d = await svc.review_document(db, await _case(db, cid), ctx, did, body.get("decision", ""), body.get("reason"))
    return {"id": d.id, "status": d.status, "reason": d.reason}


@router.post("/sam/onboarding/cases/{cid}/complete")
async def complete(cid: str, body: dict = Body(default={}), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case(db, cid)
    await svc.complete_stage(db, case, ctx, body.get("note"))
    return svc.staff_view(case)


@router.post("/sam/onboarding/cases/{cid}/waive")
async def waive(cid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.waive")), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case(db, cid)
    await svc.waive_stage(db, case, ctx, body.get("stage") or case.stage, body.get("reason", ""))
    return svc.staff_view(case)


@router.post("/sam/onboarding/cases/{cid}/notes")
async def add_note(cid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    """Internal notes. The applicant never sees them."""
    return await _note(db, await _case(db, cid), ctx, "note", body.get("text"))


@router.post("/sam/onboarding/cases/{cid}/edd-sign-off")
async def edd_sign_off(cid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.sanctions.act")), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-147: high-risk cases need a compliance sign-off before approval."""
    return await _note(db, await _case(db, cid), ctx, "edd_sign_off", body.get("text") or "Enhanced due diligence reviewed.")


async def _note(db: AsyncSession, case: OnboardingCase, ctx: Ctx, kind: str, text: str | None) -> dict:
    from app.core.audit import audit
    from app.core.types import utcnow

    case.notes_json = [*(case.notes_json or []), {"kind": kind, "text": (text or "")[:1000], "by": ctx.user_id, "at": utcnow().isoformat()}]
    if kind == "edd_sign_off":
        await audit(db, ctx, "onboarding.edd_signed_off", "onboarding_case", case.id, company_id=case.company_id)
    return {"ok": True}


@router.post("/sam/onboarding/cases/{cid}/envelopes")
async def send_envelope(cid: str, body: dict = Body(default={}), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    e = await svc.send_envelope(db, await _case(db, cid), ctx, body.get("agreement") or "Treasury services agreement")
    return {"ref": e.provider_ref, "status": e.status}


@router.post("/sam/onboarding/cases/{cid}/envelopes/{ref}/simulate")
async def simulate_signer(cid: str, ref: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    """Dev panel (SAM-174 style): act as the e-sign provider for one signer."""
    if settings.env != "dev":
        raise AppError("NOT_FOUND", "Not available.")
    e = await svc.esign_webhook(db, ref, body.get("signer", ""), body.get("status", ""))
    return {"status": e.status, "certificate": e.certificate_hash}


@router.post("/sam/onboarding/cases/{cid}/setup/{name}")
async def finish_setup(cid: str, name: str, ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    await svc.finish_setup_task(db, await _case(db, cid), ctx, name)
    return {"ok": True}


@router.post("/sam/onboarding/cases/{cid}/activate")
async def activate(cid: str, ctx: Ctx = Depends(require_bo("bo.onboarding.activate")), db: AsyncSession = Depends(get_db, scope="function")):
    case = await _case(db, cid)
    await svc.activate(db, case, ctx, True)
    return svc.staff_view(case)


@router.post("/sam/onboarding/rescreen")
async def rescreen(ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db, scope="function")):
    """BJ-34: re-screen every activated case against the current list. New hits reopen the compliance queue (an open hit with an audit entry); cleared ones stay cleared."""
    cases = (await db.scalars(select(OnboardingCase).where(OnboardingCase.status == "activated"))).all()
    new = 0
    for c in cases:
        new += (await svc.run_sanctions(db, c, ctx)).result_json.get("new_hits", 0)
    return {"cases": len(cases), "new_hits": new}


@router.get("/sam/onboarding/outbox")
async def outbox(ref: str, ctx: Ctx = Depends(require_bo("bo.onboarding.work")), db: AsyncSession = Depends(get_db_read)):
    """Dev mailbox and SMS outbox for a case (SAM-141), so a demo can read the verification codes."""
    if settings.env != "dev":
        raise AppError("NOT_FOUND", "Not available.")
    case = await _case_by_ref(db, ref)
    rows = (await db.scalars(select(DevOutbox).where(DevOutbox.company_id == case.company_id).order_by(DevOutbox.at.desc()).limit(20))).all()
    return {"items": [{"channel": r.channel, "to": r.to_addr, "subject": r.subject, "body": r.body, "at": r.at.isoformat()} for r in rows]}
