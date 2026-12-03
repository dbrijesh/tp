"""Auth, MFA, step-up, first-login, password reset, profile (AUTH-*, PREF-*) — SPEC 9.1 AUTH / ME."""
from __future__ import annotations

import io
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.sam import params as sam_params
from app.auth import service as auth
from app.core import security
from app.core.audit import audit
from app.core.config import settings
from app.core.db import get_db
from app.core.deps import Ctx, authenticated, get_ctx
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.entitlements import service as ents
from app.models.comms import Bulletin, ContactPoint
from app.models.identity import Company, Device, LoginEvent, MfaFactor, PasswordReset, StepUpChallenge, User, UserSession
from app.simulators import notifications

router = APIRouter(prefix="/auth", tags=["auth"])
me_router = APIRouter(prefix="/me", tags=["me"])
COOKIE = "rt"


class LoginIn(BaseModel):
    company_id: str | None = None
    login_id: str
    password: str
    fp: str | None = None


class MfaIn(BaseModel):
    mfa_token: str
    code: str
    method: str | None = None


def _qr_svg(uri: str) -> str:
    import qrcode
    import qrcode.image.svg

    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def _set_cookie(resp: Response, refresh: str) -> None:
    resp.set_cookie(COOKIE, refresh, httponly=True, samesite="lax", secure=False, path="/api/v1/auth", max_age=12 * 3600)


async def _session_payload(s: AsyncSession, user: User, sess: UserSession) -> dict:
    company = await s.get(Company, user.company_id) if user.company_id else None
    bulletins = []
    if user.company_id:
        now = utcnow()
        rows = (await s.scalars(select(Bulletin).where(Bulletin.banner.is_(True), Bulletin.start_at <= now))).all()
        for b in rows:
            aud = b.audience_json or {}
            if b.end_at and b.end_at < now:
                continue
            if aud.get("company_ids") and user.company_id not in aud["company_ids"]:
                continue
            if aud.get("segments") and company and company.segment not in aud["segments"]:
                continue
            bulletins.append({"id": b.id, "title": b.title, "body_md": b.body_md, "priority": b.priority})
    return {"access_token": auth.access_token(user, sess), "token_type": "bearer", "expires_in": 900, "session_id": sess.id,
            "user": user_dict(user), "company": company_dict(company), "banner_bulletins": bulletins,
            "idle_timeout_seconds": sam_params.get("session.idle_timeout_seconds"), "warning_seconds": sam_params.get("session.warning_seconds"), "impersonated_by": sess.impersonated_by, "session_risk": sess.risk_score}


def user_dict(u: User) -> dict:
    return {"id": u.id, "login_id": u.login_id, "display_name": u.display_name, "email": u.email, "mobile": u.mobile, "user_type": u.user_type,
            "staff_role": u.staff_role, "company_id": u.company_id, "timezone": u.timezone, "locale": u.locale, "landing_page": u.landing_page,
            "security_phrase": u.security_phrase, "prefs": u.prefs_json or {}, "last_login_at": u.last_login_at}


def company_dict(c: Company | None) -> dict | None:
    return None if c is None else {"id": c.id, "name": c.name, "short_code": c.short_code, "segment": c.segment, "base_currency": c.base_currency,
                                  "environment": c.environment, "settings": c.settings_json or {}, "parent_company_id": c.parent_company_id}


async def _maybe_skip_mfa(db: AsyncSession, request: Request, response: Response, result: dict) -> dict:
    """With MFA_REQUIRED=false a correct password opens the session straight away."""
    if settings.mfa_required or not result.get("mfa_required"):
        return result
    user, sess, refresh = await auth.mfa_verify(db, request, result["mfa_token"], "", None, skip_factor=True)
    _set_cookie(response, refresh)
    return await _session_payload(db, user, sess)


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    return await _maybe_skip_mfa(db, request, response, await auth.login(db, request, body.company_id, body.login_id, body.password, body.fp, staff=False))


@router.post("/bo/login")
async def bo_login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    """Back Office staff sign-in (SSO simulated: staff user ID + password + token)."""
    return await _maybe_skip_mfa(db, request, response, await auth.login(db, request, None, body.login_id, body.password, body.fp, staff=True))


@router.get("/login-page")
async def login_page(db: AsyncSession = Depends(get_db, scope="function")):
    """Branding and login message for the sign-in screen (BO-19)."""
    from app.models.identity import Bank

    bank = await db.scalar(select(Bank).limit(1))
    return {"bank_name": bank.name if bank else "Demo Bank", "primary_color": bank.primary_color if bank else "#54B848",
            "logo_url": bank.logo_url if bank else None, "message": bank.login_message if bank else None, "release": settings.release_version,
            "env": settings.env, "mfa_required": settings.mfa_required}


@router.post("/mfa/verify")
async def mfa_verify(body: MfaIn, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    user, sess, refresh = await auth.mfa_verify(db, request, body.mfa_token, body.code, body.method)
    _set_cookie(response, refresh)
    return await _session_payload(db, user, sess)


@router.post("/refresh")
async def refresh(request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    if request.headers.get("x-requested-with") != "XMLHttpRequest":  # CSRF protection for the cookie-based refresh
        raise AppError("FORBIDDEN", "Missing CSRF header.")
    tok = request.cookies.get(COOKIE)
    if not tok:
        raise AppError("UNAUTHENTICATED")
    sess = await db.scalar(select(UserSession).where(UserSession.refresh_hash == security.sha256(tok), UserSession.revoked_at.is_(None)))
    if sess is None:
        raise AppError("SESSION_EXPIRED")
    now = utcnow()
    if now - sess.last_seen_at > timedelta(minutes=15) or now - sess.created_at > timedelta(hours=12):
        sess.revoked_at = now
        await db.commit()
        raise AppError("SESSION_EXPIRED", "You were signed out after a period of inactivity. Sign in again.")
    user = await db.get(User, sess.user_id)
    new = security.new_token(32)  # rotating refresh token
    sess.refresh_hash = security.sha256(new)
    sess.last_seen_at = now
    _set_cookie(response, new)
    return await _session_payload(db, user, sess)


@router.post("/logout")
async def logout(response: Response, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    sess = await db.get(UserSession, ctx.session_id)
    if sess:
        sess.revoked_at = utcnow()
    await audit(db, ctx, "auth.logout", "session", ctx.session_id)
    response.delete_cookie(COOKIE, path="/api/v1/auth")
    return {"ok": True}


@router.post("/keepalive")
async def keepalive(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """Used by the session-timeout warning dialog (AUTH-05)."""
    sess = await db.get(UserSession, ctx.session_id)
    sess.last_seen_at = utcnow()
    return {"ok": True}


# ---- step-up --------------------------------------------------------------------------------------------------
class StepUpIn(BaseModel):
    code: str


@router.post("/step-up/{challenge_id}")
async def step_up(challenge_id: str, body: StepUpIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    try:
        tok = await auth.complete_step_up(db, ctx, challenge_id, body.code)
    except AppError:
        await db.commit()
        raise
    return {"step_up_token": tok, "valid_for_seconds": 300}


class ActivateIn(BaseModel):
    token: str


@router.post("/activate")
async def activate(body: ActivateIn, db: AsyncSession = Depends(get_db, scope="function")):
    """One-time activation link from the (simulated) activation email -> starts the first-login wizard."""
    user = await db.scalar(select(User).where(User.activation_token == security.sha256(body.token)))
    if user is None or user.status == "deleted":
        raise AppError("VALIDATION_ERROR", "This activation link is not valid any more. Ask your administrator for a new one.")
    return {"setup_token": security.make_jwt({"typ": "setup", "sub": user.id}, timedelta(minutes=30)), "login_id": user.login_id,
            "display_name": user.display_name}


# ---- first login (AUTH-04) ----------------------------------------------------------------------------------
@router.get("/first-login/mfa-setup")
async def first_login_mfa_setup(setup_token: str, db: AsyncSession = Depends(get_db, scope="function")):
    claims = security.decode_jwt(setup_token)
    if claims.get("typ") != "setup":
        raise AppError("UNAUTHENTICATED")
    user = await db.get(User, claims["sub"])
    secret = security.new_totp_secret()
    uri = security.totp_uri(secret, user.login_id)
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": _qr_svg(uri), "dev_hint": "In the demo you can read the current code at /dev/token-viewer"}


class FirstLoginIn(BaseModel):
    setup_token: str
    new_password: str
    security_phrase: str = Field(min_length=3, max_length=80)
    landing_page: str = "dashboard"
    accept_terms: bool
    terms_version: str = "2026.1"
    totp_secret: str
    totp_code: str
    fp: str | None = None


@router.post("/first-login/complete")
async def first_login_complete(body: FirstLoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    claims = security.decode_jwt(body.setup_token)
    if claims.get("typ") != "setup":
        raise AppError("UNAUTHENTICATED")
    user = await db.get(User, claims["sub"])
    if not body.accept_terms:
        raise AppError("VALIDATION_ERROR", "Accept the terms to continue.", {"fields": [{"field": "accept_terms", "message": "Required"}]})
    problems = security.check_password_policy(body.new_password, user.login_id)
    if problems:
        raise AppError("VALIDATION_ERROR", " ".join(problems), {"fields": [{"field": "new_password", "message": p} for p in problems]})
    ok, counter = security.verify_totp(body.totp_secret, body.totp_code)
    if not ok:
        raise AppError("MFA_INVALID")
    user.password_hash = security.hash_password(body.new_password)
    user.security_phrase = body.security_phrase
    user.landing_page = body.landing_page
    user.terms_version = body.terms_version
    user.status = "active"
    user.must_change_password = False
    user.first_login_done = True
    user.activation_token = None
    await db.execute(__import__("sqlalchemy").delete(MfaFactor).where(MfaFactor.user_id == user.id))  # MFA reset flows re-enrol
    db.add(MfaFactor(id=uuid7(), user_id=user.id, type="totp", secret_enc=security.encrypt(body.totp_secret), label="Authenticator app",
                     last_counter=counter, last_used_at=utcnow()))
    await audit(db, None, "auth.first_login_completed", "user", user.id, company_id=user.company_id, actor_user_id=user.id, actor_type="client")
    ua_hash = security.sha256(f"{body.fp or ''}|{request.headers.get('user-agent') or ''}")
    from app.auth import geo

    sess, refresh = await auth.create_session(db, user, request, ua_hash, geo.lookup(auth.client_ip(request), request.headers.get("x-demo-geo")), True)
    _set_cookie(response, refresh)
    return await _session_payload(db, user, sess)


# ---- forgot / reset password (AUTH-07) --------------------------------------------------------------------
class ForgotIn(BaseModel):
    company_id: str
    login_id: str


@router.post("/password/forgot")
async def forgot(body: ForgotIn, db: AsyncSession = Depends(get_db, scope="function")):
    user, company = await auth.find_user(db, body.company_id, body.login_id)
    if user and user.email and user.status == "active":
        tok = security.new_token(32)
        db.add(PasswordReset(id=uuid7(), user_id=user.id, token_hash=security.sha256(tok), expires_at=utcnow() + timedelta(hours=1)))
        link = f"http://localhost:5173/reset-password?token={tok}"
        await notifications.send(db, "email", user.email, f"Hello {user.display_name},\n\nUse this link to reset your password (valid for 1 hour). "
                                 f"You will also need your authenticator code.\n\n{link}\n\nIf you did not ask for this, ignore this email.",
                                 subject="Reset your password", user_id=user.id, company_id=user.company_id)
        await audit(db, None, "auth.password_reset_requested", "user", user.id, company_id=user.company_id, actor_type="client", actor_user_id=user.id)
    return {"ok": True, "message": "If the user exists, we sent a reset link to the registered email."}


class ResetIn(BaseModel):
    token: str
    new_password: str
    mfa_code: str


@router.post("/password/reset")
async def reset(body: ResetIn, db: AsyncSession = Depends(get_db, scope="function")):
    pr = await db.scalar(select(PasswordReset).where(PasswordReset.token_hash == security.sha256(body.token), PasswordReset.used_at.is_(None)))
    if pr is None or pr.expires_at < utcnow():
        raise AppError("VALIDATION_ERROR", "This reset link has expired. Ask for a new one.")
    user = await db.get(User, pr.user_id)
    if not await auth.verify_factor(db, user, body.mfa_code):
        await db.commit()
        raise AppError("MFA_INVALID")
    problems = security.check_password_policy(body.new_password, user.login_id)
    if problems:
        raise AppError("VALIDATION_ERROR", " ".join(problems), {"fields": [{"field": "new_password", "message": p} for p in problems]})
    user.password_hash = security.hash_password(body.new_password)
    user.failed_attempts = 0
    user.locked_until = None
    pr.used_at = utcnow()
    for s_ in (await db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)))).all():
        s_.revoked_at = utcnow()
    await audit(db, None, "auth.password_reset", "user", user.id, company_id=user.company_id, actor_user_id=user.id, actor_type="client")
    if user.company_id:
        await alerts.emit(db, "sec.password_changed", user.company_id, user_id=user.id, title="Your password was changed",
                          body="If you did not do this, contact your administrator immediately.")
    return {"ok": True}


# ---- MFA factors ------------------------------------------------------------------------------------------
@router.get("/mfa/factors")
async def list_factors(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(MfaFactor).where(MfaFactor.user_id == ctx.user_id))).all()
    return {"items": [{"id": f.id, "type": f.type, "label": f.label, "created_at": f.created_at, "last_used_at": f.last_used_at} for f in rows]}


@router.post("/mfa/factors")
async def begin_enrol(ctx: Ctx = Depends(authenticated())):
    secret = security.new_totp_secret()
    uri = security.totp_uri(secret, ctx.user.login_id)
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": _qr_svg(uri)}


class ConfirmFactorIn(BaseModel):
    secret: str
    code: str
    label: str = "Authenticator app"


@router.post("/mfa/factors/confirm")
async def confirm_enrol(body: ConfirmFactorIn, request: Request, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "mfa_change")
    ok, counter = security.verify_totp(body.secret, body.code)
    if not ok:
        raise AppError("MFA_INVALID")
    f = MfaFactor(id=uuid7(), user_id=ctx.user_id, type="totp", secret_enc=security.encrypt(body.secret), label=body.label, last_counter=counter)
    db.add(f)
    await audit(db, ctx, "auth.mfa_enrolled", "mfa_factor", f.id, after={"type": "totp", "label": body.label})
    if ctx.company_id:
        await alerts.emit(db, "sec.mfa_changed", ctx.company_id, user_id=ctx.user_id, title="A new MFA method was added to your account")
    return {"id": f.id}


@router.delete("/mfa/factors/{factor_id}")
async def delete_factor(factor_id: str, request: Request, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    await auth.require_step_up(db, request, ctx, "mfa_change")
    rows = (await db.scalars(select(MfaFactor).where(MfaFactor.user_id == ctx.user_id))).all()
    f = next((r for r in rows if r.id == factor_id), None)
    if f is None:
        raise AppError("NOT_FOUND")
    if len(rows) <= 1:
        raise AppError("VALIDATION_ERROR", "You need at least one MFA method. Add another before removing this one.")
    await db.delete(f)
    await audit(db, ctx, "auth.mfa_removed", "mfa_factor", factor_id)
    if ctx.company_id:
        await alerts.emit(db, "sec.mfa_changed", ctx.company_id, user_id=ctx.user_id, title="An MFA method was removed from your account")
    return {"ok": True}


# ---- WebAuthn passkeys (optional second factor) -------------------------------------------------------------
@router.post("/webauthn/register")
async def webauthn_register(ctx: Ctx = Depends(authenticated())):
    from app.auth import passkeys

    return await passkeys.begin_registration(ctx)


@router.post("/webauthn/register/finish")
async def webauthn_register_finish(body: dict, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    from app.auth import passkeys

    return await passkeys.finish_registration(db, ctx, body)


@router.post("/webauthn/authenticate")
async def webauthn_authenticate(body: dict, db: AsyncSession = Depends(get_db, scope="function")):
    from app.auth import passkeys

    return await passkeys.begin_authentication(db, body)


@router.post("/webauthn/authenticate/finish")
async def webauthn_authenticate_finish(body: dict, request: Request, response: Response, db: AsyncSession = Depends(get_db, scope="function")):
    from app.auth import passkeys

    user, sess, refresh = await passkeys.finish_authentication(db, request, body)
    _set_cookie(response, refresh)
    return await _session_payload(db, user, sess)


# ================================================== ME =========================================================
@me_router.get("")
async def me(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    company = ctx.company
    cos = []
    if not ctx.is_bank:
        from app.models.identity import UserCompanyAccess

        ids = {ctx.user.company_id} | set((await db.scalars(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == ctx.user_id))).all())
        ids |= set(ctx.company_ids)
        cos = [{"id": c.id, "name": c.name, "short_code": c.short_code} for c in (await db.scalars(select(Company).where(Company.id.in_(ids)))).all()]
    return {"user": user_dict(ctx.user), "company": company_dict(company), "companies": cos, "impersonated_by": ctx.impersonated_by,
            "session_risk": ctx.session_risk, "release_version": settings.release_version}


@me_router.get("/entitlements")
async def my_entitlements(ctx: Ctx = Depends(authenticated())):
    return {"permissions": sorted(ctx.ent.perms), "services": sorted(ctx.ent.services),
            "account_restrictions": {k: sorted(v) for k, v in ctx.ent.restrictions.items()}, "is_bank": ctx.is_bank,
            "company_settings": ctx.settings}


@me_router.get("/sessions")
async def my_sessions(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(UserSession).where(UserSession.user_id == ctx.user_id, UserSession.revoked_at.is_(None))
                             .order_by(UserSession.created_at.desc()))).all()
    return {"items": [{"id": r.id, "ip": r.ip, "geo": r.geo_json, "created_at": r.created_at, "last_seen_at": r.last_seen_at,
                       "current": r.id == ctx.session_id, "risk_score": r.risk_score} for r in rows]}


@me_router.post("/sessions/revoke-others")
async def revoke_others(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    n = 0
    for r in (await db.scalars(select(UserSession).where(UserSession.user_id == ctx.user_id, UserSession.revoked_at.is_(None)))).all():
        if r.id != ctx.session_id:
            r.revoked_at = utcnow()
            n += 1
    await audit(db, ctx, "auth.sessions_revoked", "user", ctx.user_id, after={"revoked": n})
    return {"revoked": n}


@me_router.get("/devices")
async def my_devices(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    rows = (await db.scalars(select(Device).where(Device.user_id == ctx.user_id).order_by(Device.last_seen.desc()))).all()
    return {"items": [{"id": d.id, "label": d.label, "first_seen": d.first_seen, "last_seen": d.last_seen, "trusted": d.trusted, "info": d.info_json,
                       "current": d.id == ctx.device_id} for d in rows]}


@me_router.delete("/devices/{device_id}")
async def remove_device(device_id: str, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    d = await db.get(Device, device_id)
    if d is None or d.user_id != ctx.user_id:
        raise AppError("NOT_FOUND")
    await db.delete(d)
    return {"ok": True}


@me_router.get("/login-history")
async def login_history(ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    since = utcnow() - timedelta(days=90)
    rows = (await db.scalars(select(LoginEvent).where(LoginEvent.user_id == ctx.user_id, LoginEvent.at > since, LoginEvent.outcome != "password_ok")
                             .order_by(LoginEvent.at.desc()).limit(500))).all()
    return {"items": [{"id": r.id, "at": r.at, "outcome": r.outcome, "ip": r.ip, "geo": r.geo_json, "new_device": r.new_device,
                       "user_agent": r.user_agent} for r in rows]}


class PrefsIn(BaseModel):
    display_name: str | None = None
    email: str | None = None
    mobile: str | None = None
    timezone: str | None = None
    locale: str | None = None
    landing_page: str | None = None
    date_format: str | None = None
    number_format: str | None = None
    default_account_id: str | None = None
    default_date_range: str | None = None
    debits_negative: bool | None = None
    debits_red: bool | None = None
    density: str | None = None
    language: str | None = None


@me_router.patch("/preferences")
async def update_prefs(body: PrefsIn, request: Request, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    u = await db.get(User, ctx.user_id)
    data = body.model_dump(exclude_unset=True)
    before = {k: (getattr(u, k, None) if hasattr(u, k) else (u.prefs_json or {}).get(k)) for k in data}
    contact_change = ("email" in data and data["email"] != u.email) or ("mobile" in data and data["mobile"] != u.mobile)
    if contact_change:
        await auth.require_step_up(db, request, ctx, "contact_change")  # AUTH-03: alert contact details
    for k in ("display_name", "email", "mobile", "timezone", "locale", "landing_page"):
        if k in data and data[k] is not None:
            setattr(u, k, data[k])
    prefs = dict(u.prefs_json or {})
    for k in ("date_format", "number_format", "default_account_id", "default_date_range", "debits_negative", "debits_red", "density", "language"):
        if k in data:
            prefs[k] = data[k]
    u.prefs_json = prefs
    await audit(db, ctx, "profile.updated", "user", u.id, before=before, after=data)
    if contact_change and ctx.company_id:
        await alerts.emit(db, "sec.contact_changed", ctx.company_id, user_id=u.id, title="Your contact details were changed",
                          body="If you did not do this, contact your administrator immediately.")
        if before.get("email") and before["email"] != u.email:  # tell the OLD contact (ALRT-03)
            await notifications.send(db, "email", before["email"], "Your contact email was changed. If this was not you, contact the bank now.",
                                     subject="Contact details changed", user_id=u.id, company_id=u.company_id)
        if "mobile" in data and before.get("mobile") and before["mobile"] != u.mobile:
            await notifications.send(db, "sms", before["mobile"], "Your mobile number on the eTreasury portal was changed. Not you? Call the bank.",
                                     user_id=u.id, company_id=u.company_id)
    ents.invalidate(u.id)
    return {"user": user_dict(u)}


class SwitchIn(BaseModel):
    company_id: str


@me_router.post("/switch-company")
async def switch_company(body: SwitchIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    from app.core.deps import _hierarchy_ids
    from app.models.identity import UserCompanyAccess

    allowed = {ctx.user.company_id} | set((await db.scalars(select(UserCompanyAccess.company_id).where(UserCompanyAccess.user_id == ctx.user_id))).all())
    if ctx.user.company_id:
        allowed |= set(await _hierarchy_ids(db, ctx.user.company_id))
    if body.company_id not in allowed:
        raise AppError("FORBIDDEN")
    sess = await db.get(UserSession, ctx.session_id)
    sess.active_company_id = body.company_id
    await audit(db, ctx, "auth.company_switched", "company", body.company_id)
    return {"ok": True, "access_token": auth.access_token(ctx.user, sess)}


class VerifyContactIn(BaseModel):
    type: str
    value: str


@me_router.post("/contact/request-code")
async def contact_request_code(body: VerifyContactIn, ctx: Ctx = Depends(authenticated()), db: AsyncSession = Depends(get_db, scope="function")):
    """PREF-01: mobile number verified by code (sent via the simulated gateway)."""
    code = f"{__import__('random').randint(0, 999999):06d}"
    cp = await db.scalar(select(ContactPoint).where(ContactPoint.user_id == ctx.user_id, ContactPoint.type == body.type, ContactPoint.value == body.value))
    if cp is None:
        cp = ContactPoint(id=uuid7(), user_id=ctx.user_id, type=body.type, value=body.value)
        db.add(cp)
    cp.verify_code = code
    cp.verified_at = None
    await notifications.send(db, "sms" if body.type in ("sms", "voice") else "email", body.value, f"Your Demo Bank verification code is {code}",
                             subject="Verification code", user_id=ctx.user_id, company_id=ctx.company_id)
    return {"ok": True, "contact_point_id": cp.id}
