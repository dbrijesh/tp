"""Identity API, phase 28 (SPEC_BANK_ADMIN 4.1, 4.2). Client routes: passkeys, push, step-up, recovery. Staff routes: adoption, tokens, authenticator actions, attributes, elevation, access scan.
Routes under /auth/ are public on purpose (sign-in, pairing from a phone, recovery by a locked-out user); each proves itself with a signature or a code."""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.auth.router import _session_payload, _set_cookie
from app.auth import geo
from app.core.audit import audit
from app.core.db import get_db, get_db_read
from app.core.deps import Ctx, authenticated, require_bo
from app.core.errors import AppError
from app.core.types import utcnow
from app.domain.sam.foundations import staff_scope
from app.identity2 import service as ident
from app.models.identity import User
from app.models.identity2 import AccessFlag, AuthDecision, Authenticator, ElevationRequest, RecoveryAttempt, StaffAttribute

router = APIRouter(tags=["identity"])


def _elev(r: ElevationRequest) -> dict:
    return {"id": r.id, "user_id": r.user_id, "role": r.role, "company_id": r.scope_company_id, "reason": r.reason, "case_no": r.case_no, "minutes": r.minutes, "status": r.status,
            "reasons": r.policy_reasons_json, "starts_at": r.starts_at.isoformat() if r.starts_at else None, "expires_at": r.expires_at.isoformat() if r.expires_at else None, "decided_by": r.decided_by}


# ---- client: passkeys (SAM-188, 190, 192) -------------------------------------------------------------------------------------------------------
@router.get("/identity/authenticators")
async def my_authenticators(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db_read)):
    return {"items": [ident.authenticator_dict(a) for a in await ident.active_authenticators(db, ctx.user_id)]}


@router.post("/identity/passkeys/begin")
async def passkey_begin(ctx: Ctx = Depends(authenticated())):
    return ident.new_challenge("passkey_register", ctx.user_id)


@router.post("/identity/passkeys")
async def passkey_register(body: dict = Body(...), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    a = await ident.register_passkey(db, ctx, body.get("challenge_id", ""), body.get("public_key_pem", ""), body.get("signature", ""), body.get("label", ""), body.get("platform", "platform"))
    return ident.authenticator_dict(a)


@router.delete("/identity/authenticators/{aid}")
async def my_revoke(aid: str, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.get(Authenticator, aid)
    if not a or a.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Authenticator not found.")
    return ident.authenticator_dict(await ident.revoke(db, ctx, a, "Removed by the user"))


# ---- client: step-up (SAM-193) ---------------------------------------------------------------------------------------------------------------------
@router.post("/identity/adaptive/check")
async def adaptive(body: dict = Body(...), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Ask what a sensitive action needs right now. The answer and its reasons are logged."""
    return await ident.adaptive_check(db, ctx, body.get("action", ""))


@router.post("/identity/stepup/passkey/begin")
async def stepup_begin(ctx: Ctx = Depends(authenticated())):
    return ident.new_challenge("passkey_assert", ctx.user_id)


@router.post("/identity/stepup/passkey")
async def stepup_passkey(body: dict = Body(...), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    await ident.assert_passkey(db, ctx.user, body.get("challenge_id", ""), body.get("authenticator_id", ""), body.get("signature", ""))
    st = await ident.grant_step_up(db, ctx.session_id, ctx.user_id, "passkey")
    return {"ok": True, "method": st.method, "valid_until": st.expires_at.isoformat()}


@router.post("/identity/push/pair-begin")
async def push_pair_begin(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    return await ident.pair_begin(db, ctx)


@router.post("/identity/push/request")
async def push_request(body: dict = Body(default={}), ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """The portal shows the returned number. Sensitive payloads (amount, payee) go in `details` so the phone shows what is being signed."""
    pc = await ident.push_request(db, ctx, body.get("purpose", "step_up"), body.get("details") or {})
    return {"id": pc.id, "number": pc.number, "expires_at": pc.expires_at.isoformat()}


@router.get("/identity/push/{pid}")
async def push_status(pid: str, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    pc = await ident.push_status(db, ctx, pid)
    return {"id": pc.id, "status": pc.status, "purpose": pc.purpose}


# ---- public: authenticator side, sign in, recovery (signed or code-checked) --------------------------------------------------------------
@router.post("/auth/push/pair")
async def push_pair(body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    a = await ident.pair_finish(db, body.get("code", ""), body.get("public_key_pem", ""), body.get("label", ""))
    return {"authenticator_id": a.id, "label": a.label}


@router.get("/auth/push/pending")
async def push_pending(authenticator_id: str, db: AsyncSession = Depends(get_db_read)):
    return {"items": await ident.push_pending(db, authenticator_id)}


@router.post("/auth/push/respond")
async def push_respond(body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    pc = await ident.push_respond(db, body.get("authenticator_id", ""), body.get("challenge_id", ""), int(body.get("number", 0)), bool(body.get("approve")), body.get("signature", ""))
    return {"status": pc.status}


async def _login_user(db: AsyncSession, company_id: str | None, login_id: str, staff: bool = False) -> User:
    user, _co = await auth.find_user(db, company_id, login_id, staff)
    if user is None or user.status in ("suspended", "deleted", "locked") or (user.locked_until and user.locked_until > utcnow()):
        raise AppError("INVALID_CREDENTIALS")
    return user


@router.post("/auth/passkey/begin")
async def passkey_login_begin(body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    """SAM-190: passwordless sign-in. Unknown users get a challenge too, so the answer does not say who exists."""
    try:
        user = await _login_user(db, body.get("company_id"), body.get("login_id", ""), bool(body.get("staff")))
    except AppError:
        return {**ident.new_challenge("passkey_login", "nobody"), "authenticators": []}
    keys = await ident.active_authenticators(db, user.id, "passkey")
    return {**ident.new_challenge("passkey_login", user.id), "authenticators": [k.id for k in keys]}


@router.post("/auth/passkey/login")
async def passkey_login(request: Request, response: Response, body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    return await _passkey_login(body, request, response, db)


async def _passkey_login(body: dict, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    user = await _login_user(db, body.get("company_id"), body.get("login_id", ""), bool(body.get("staff")))
    a = await ident.assert_passkey(db, user, body.get("challenge_id", ""), body.get("authenticator_id", ""), body.get("signature", ""), "passkey_login")
    from app.core import security
    ip = auth.client_ip(request)
    ginfo = geo.lookup(ip, request.headers.get("x-demo-geo"))
    dh = security.sha256(f"{body.get('fp') or ''}|{request.headers.get('user-agent') or ''}")
    sess, refresh = await auth.create_session(db, user, request, dh, ginfo, False)
    await ident.grant_step_up(db, sess.id, user.id, "passkey")  # signing in with a passkey is already a strong step
    await audit(db, None, "auth.passkey_login", "authenticator", a.id, company_id=user.company_id, actor_user_id=user.id, actor_type="bank" if user.user_type == "bank" else "client")
    _set_cookie(response, refresh)
    return await _session_payload(db, user, sess)


@router.post("/auth/recovery/start")
async def recovery_start(body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    return await ident.recovery_start(db, body.get("company_id"), body.get("login_id", ""))


@router.post("/auth/recovery/{rid}/verify")
async def recovery_verify(rid: str, body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    return await ident.recovery_verify(db, rid, body.get("email_code", ""), body.get("sms_code", ""), body.get("id_image", ""), body.get("selfie", ""))


@router.post("/auth/recovery/{rid}/challenge")
async def recovery_challenge(rid: str, body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.get(RecoveryAttempt, rid)
    if not a or a.status != "enroll" or body.get("enroll_token") != a.enroll_token:
        raise AppError("NOT_FOUND", "That recovery was not found or is already finished. Start again.")
    return ident.new_challenge("recovery_enroll", a.user_id)


@router.post("/auth/recovery/{rid}/enroll")
async def recovery_enroll(rid: str, body: dict = Body(...), db: AsyncSession = Depends(get_db, scope="function")):
    return await ident.recovery_enroll(db, rid, body.get("enroll_token", ""), body.get("public_key_pem", ""), body.get("label", ""), body.get("challenge_id", ""), body.get("signature", ""))


# ---- staff (SAM-191, 198, 199) ---------------------------------------------------------------------------------------------------------------------
@router.get("/sam/identity/adoption")
async def adoption(ctx: Ctx = Depends(require_bo("bo.identity.view")), db: AsyncSession = Depends(get_db_read)):
    return {**await ident.adoption(db), "tokens": await ident.token_holders(db), "sunset": await ident.sunset_get(db)}


@router.put("/sam/identity/token-sunset")
async def sunset_set(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.identity.act")), db: AsyncSession = Depends(get_db, scope="function")):
    return await ident.sunset_set(db, ctx, body.get("issue_blocked_from"), body.get("companies"))


@router.post("/sam/identity/tokens/issue")
async def token_issue(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.identity.act")), db: AsyncSession = Depends(get_db, scope="function")):
    ok, why = await ident.token_issue_allowed(db)
    if not ok:
        raise AppError("CONFLICT", why)
    u = await db.get(User, body.get("user_id", ""))
    if not u or u.user_type != "client":
        raise AppError("NOT_FOUND", "User not found.")
    await audit(db, ctx, "auth.token_issued", "user", u.id, reason=body.get("reason") or "Hardware token issued", company_id=u.company_id)
    return {"ok": True, "user_id": u.id}


@router.get("/sam/identity/users/{uid}")
async def user_security(uid: str, ctx: Ctx = Depends(require_bo("bo.identity.view")), db: AsyncSession = Depends(get_db_read)):
    u = await db.get(User, uid)
    scope = staff_scope(ctx)
    if not u or (scope is not None and u.company_id not in scope):
        raise AppError("NOT_FOUND", "User not found.")
    auths = (await db.scalars(select(Authenticator).where(Authenticator.user_id == uid).order_by(Authenticator.created_at.desc()))).all()
    return {"user": {"id": u.id, "login_id": u.login_id, "name": u.display_name, "status": u.status}, "authenticators": [ident.authenticator_dict(a) for a in auths], "history": await ident.history(db, uid, 50)}


@router.post("/sam/identity/authenticators/{aid}/revoke")
async def staff_revoke(aid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.identity.act")), db: AsyncSession = Depends(get_db, scope="function")):
    a = await db.get(Authenticator, aid)
    scope = staff_scope(ctx)
    if not a or (scope is not None and a.company_id not in scope):
        raise AppError("NOT_FOUND", "Authenticator not found.")
    if len((body.get("reason") or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Give a reason, for example lost phone.")
    return ident.authenticator_dict(await ident.revoke(db, ctx, a, body["reason"]))


@router.post("/sam/identity/users/{uid}/revoke-all")
async def staff_revoke_all(uid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.identity.act")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await db.get(User, uid)
    scope = staff_scope(ctx)
    if not u or (scope is not None and u.company_id not in scope):
        raise AppError("NOT_FOUND", "User not found.")
    if len((body.get("reason") or "").strip()) < 5:
        raise AppError("VALIDATION_ERROR", "Give a reason, for example lost phone.")
    return {"revoked": await ident.revoke_all(db, ctx, uid, body.get("kind"), body["reason"])}


@router.post("/sam/identity/users/{uid}/invite-passkey")
async def invite(uid: str, ctx: Ctx = Depends(require_bo("bo.identity.act")), db: AsyncSession = Depends(get_db, scope="function")):
    u = await db.get(User, uid)
    if not u or u.user_type != "client":
        raise AppError("NOT_FOUND", "User not found.")
    await audit(db, ctx, "auth.passkey_invited", "user", u.id, reason="Passkey enrollment invitation sent", company_id=u.company_id)
    return {"sent_to": u.email, "message": "An invitation to set up a passkey was sent."}


@router.get("/sam/identity/recoveries")
async def recoveries(ctx: Ctx = Depends(require_bo("bo.identity.view")), db: AsyncSession = Depends(get_db_read)):
    scope = staff_scope(ctx)
    q = select(RecoveryAttempt).order_by(RecoveryAttempt.created_at.desc()).limit(100)
    if scope is not None:
        q = q.where(RecoveryAttempt.company_id.in_(scope))
    return {"items": [{"id": r.id, "user_id": r.user_id, "company_id": r.company_id, "status": r.status, "steps": r.steps_json, "failure": r.failure, "created_at": r.created_at.isoformat()} for r in (await db.scalars(q)).all()]}


@router.get("/sam/identity/decisions")
async def decisions(user_id: str | None = None, ctx: Ctx = Depends(require_bo("bo.identity.view")), db: AsyncSession = Depends(get_db_read)):
    q = select(AuthDecision).order_by(AuthDecision.at.desc()).limit(100)
    if user_id:
        q = q.where(AuthDecision.user_id == user_id)
    scope = staff_scope(ctx)
    if scope is not None:
        q = q.where(AuthDecision.company_id.in_(scope))
    return {"items": [{"id": d.id, "user_id": d.user_id, "at": d.at.isoformat(), "action": d.action, "decision": d.decision, "reasons": d.reasons_json} for d in (await db.scalars(q)).all()]}


# ---- staff workforce access (SAM-202..206, ENT-30..32) ----------------------------------------------------------------------------------------
def _attr(a: StaffAttribute) -> dict:
    return {"user_id": a.user_id, "region": a.region, "segment": a.segment, "institution": a.institution, "team": a.team, "clearance": a.clearance, "employment_status": a.employment_status,
            "on_shift": a.on_shift, "device_managed": a.device_managed, "network_zone": a.network_zone, "training": a.training_json, "job_profile": a.job_profile, "manager_id": a.manager_id}


@router.get("/sam/access/attributes/{uid}")
async def attrs_get(uid: str, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db_read)):
    a = await ident.staff_attr(db, uid)
    return _attr(a) if a else {"user_id": uid, "clearance": 1, "employment_status": "active", "on_shift": True, "device_managed": True, "network_zone": "bank"}


@router.put("/sam/access/attributes/{uid}")
async def attrs_put(uid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.access.attributes")), db: AsyncSession = Depends(get_db, scope="function")):
    if uid == ctx.user_id:
        raise AppError("FORBIDDEN", "You cannot change your own attributes.")
    return _attr(await ident.set_staff_attr(db, ctx, uid, body))


@router.post("/sam/access/explain")
async def staff_explain(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db_read)):
    """ENT-13/32: would this staff action pass the attribute rules, and which rule says no."""
    return await ident.staff_access(db, ctx, body.get("perm", ""), body.get("company_id"), bool(body.get("vip")))


@router.post("/sam/access/elevations")
async def elevation_request(body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.access.elevate")), db: AsyncSession = Depends(get_db, scope="function")):
    return _elev(await ident.request_elevation(db, ctx, body.get("role", ""), int(body.get("minutes", 60)), body.get("reason", ""), body.get("case_no", ""), body.get("company_id")))


@router.get("/sam/access/elevations")
async def elevations(ctx: Ctx = Depends(require_bo("bo.access.elevate")), db: AsyncSession = Depends(get_db_read)):
    q = select(ElevationRequest).order_by(ElevationRequest.created_at.desc()).limit(100)
    if "bo.access.elevate.approve" not in ctx.ent.perms and "bo.access.review" not in ctx.ent.perms:
        q = q.where(ElevationRequest.user_id == ctx.user_id)
    return {"items": [_elev(r) for r in (await db.scalars(q)).all()]}


@router.post("/sam/access/elevations/{eid}/approve")
async def elevation_approve(eid: str, ctx: Ctx = Depends(require_bo("bo.access.elevate.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(ElevationRequest, eid)
    if not r:
        raise AppError("NOT_FOUND", "Request not found.")
    return _elev(await ident.decide_elevation(db, ctx, r, True))


@router.post("/sam/access/elevations/{eid}/reject")
async def elevation_reject(eid: str, ctx: Ctx = Depends(require_bo("bo.access.elevate.approve")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(ElevationRequest, eid)
    if not r:
        raise AppError("NOT_FOUND", "Request not found.")
    return _elev(await ident.decide_elevation(db, ctx, r, False))


@router.post("/sam/access/elevations/{eid}/end")
async def elevation_end(eid: str, ctx: Ctx = Depends(require_bo("bo.access.elevate")), db: AsyncSession = Depends(get_db, scope="function")):
    r = await db.get(ElevationRequest, eid)
    if not r:
        raise AppError("NOT_FOUND", "Request not found.")
    return _elev(await ident.end_elevation(db, ctx, r))


@router.post("/sam/access/scan")
async def scan(ctx: Ctx = Depends(require_bo("bo.access.scan")), db: AsyncSession = Depends(get_db, scope="function")):
    """BJ-38 on demand. The nightly scheduler calls the same function."""
    out = await ident.scan_access(db)
    await ident.expire_elevations(db)
    return {"opened": out, "disabled": await ident.auto_disable_orphans(db), **await ident.escalate_and_revoke(db)}


@router.get("/sam/access/flags")
async def flags(status: str | None = None, ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db_read)):
    q = select(AccessFlag).order_by(AccessFlag.opened_at.desc()).limit(200)
    if status:
        q = q.where(AccessFlag.status == status)
    return {"items": [await ident.flag_view(db, f) for f in (await db.scalars(q)).all()]}


@router.post("/sam/access/flags/{fid}")
async def flag_decide(fid: str, body: dict = Body(...), ctx: Ctx = Depends(require_bo("bo.access.review")), db: AsyncSession = Depends(get_db, scope="function")):
    f = await db.get(AccessFlag, fid)
    if not f:
        raise AppError("NOT_FOUND", "Line not found.")
    return await ident.flag_view(db, await ident.decide_flag(db, ctx, f, body.get("decision", "")))
