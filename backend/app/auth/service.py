"""Authentication logic (AUTH-01..09)."""
from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from cachetools import TTLCache
from fastapi import Request
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import geo
from app.core import security
from app.core.config import settings
from app.core.audit import audit
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.domain.alerts import service as alerts
from app.models.identity import Company, Device, LoginEvent, MfaFactor, StepUpChallenge, User, UserSession

MAX_FAILS = 5
LOCK_MINUTES = 15
IP_WINDOW: TTLCache = TTLCache(maxsize=10000, ttl=900)  # ip -> attempts in 15 min
DEMO_PASSWORD = "Demo!2026pass"


def client_ip(request: Request) -> str:
    return request.headers.get("x-demo-ip") or (request.client.host if request.client else "127.0.0.1")


def _ip_rate_limit(ip: str) -> None:
    n = IP_WINDOW.get(ip, 0) + 1
    IP_WINDOW[ip] = n
    if n > settings.login_ip_limit:
        raise AppError("RATE_LIMITED", "Too many sign-in attempts from this network. Wait 15 minutes and try again.")


async def _event(s: AsyncSession, outcome: str, request: Request, user: User | None = None, login_id: str | None = None,
                 company_id: str | None = None, device_id: str | None = None, geo_info: dict | None = None, new_device: bool = False) -> None:
    s.add(LoginEvent(id=uuid7(), at=utcnow(), user_id=user.id if user else None, company_id=company_id or (user.company_id if user else None),
                     login_id=login_id or (user.login_id if user else None), outcome=outcome, ip=client_ip(request),
                     user_agent=(request.headers.get("user-agent") or "")[:300], device_id=device_id, geo_json=geo_info or {}, new_device=new_device))


async def find_user(s: AsyncSession, company_code: str | None, login_id: str, staff: bool = False) -> tuple[User | None, Company | None]:
    if staff:
        u = await s.scalar(select(User).where(User.user_type == "bank", func.lower(User.login_id) == login_id.lower()))
        return u, None
    company = await s.scalar(select(Company).where(func.lower(Company.short_code) == (company_code or "").lower()))
    if not company:
        return None, None
    u = await s.scalar(select(User).where(User.company_id == company.id, func.lower(User.login_id) == login_id.lower()))
    return u, company


def mfa_challenge_token(user: User, device_hash: str, geo_info: dict, new_device: bool, ip: str) -> str:
    return security.make_jwt({"typ": "mfa", "sub": user.id, "dh": device_hash, "geo": geo_info, "nd": new_device, "ip": ip}, timedelta(minutes=5))


async def login(s: AsyncSession, request: Request, company_code: str | None, login_id: str, password: str, fp: str | None,
                staff: bool = False) -> dict:
    ip = client_ip(request)
    _ip_rate_limit(ip)
    user, company = await find_user(s, company_code, login_id, staff)
    now = utcnow()
    if user is None:
        security.verify_password(password, "$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHQ$aGFzaA")  # equalise timing
        await _event(s, "unknown_user", request, login_id=login_id)
        await s.commit()
        raise AppError("INVALID_CREDENTIALS")
    if user.status in ("suspended", "deleted"):
        await _event(s, "bad_password", request, user)
        raise AppError("INVALID_CREDENTIALS")
    if user.locked_until and user.locked_until > now:
        await _event(s, "locked", request, user)
        await s.commit()
        mins = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise AppError("ACCOUNT_LOCKED", f"This user is locked after too many failed attempts. Try again in about {mins} minutes or ask your administrator to unlock it.")
    if not security.verify_password(password, user.password_hash):
        user.failed_attempts += 1
        await _event(s, "bad_password", request, user)
        await audit(s, None, "auth.login_failed", "user", user.id, company_id=user.company_id, actor_user_id=user.id, actor_type="client",
                    outcome="failure", reason=f"attempt {user.failed_attempts}")
        if user.failed_attempts >= MAX_FAILS:
            user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            user.failed_attempts = 0
            await audit(s, None, "auth.user_locked", "user", user.id, company_id=user.company_id, actor_type="system")
            if user.company_id:
                await alerts.emit(s, "sec.failed_logins", user.company_id, user_id=user.id, title="Your account was locked after repeated failed sign-ins",
                                  body="If this was not you, contact your administrator.")
        await s.commit()  # persist the failure counter; raising would roll the request back
        raise AppError("INVALID_CREDENTIALS")
    user.failed_attempts = 0
    user.locked_until = None
    geo_info = geo.lookup(ip, request.headers.get("x-demo-geo"))
    ua = request.headers.get("user-agent") or ""
    device_hash = security.sha256(f"{fp or ''}|{ua}")
    dev = await s.scalar(select(Device).where(Device.user_id == user.id, Device.fingerprint_hash == device_hash))
    new_device = dev is None
    if user.status in ("pending_activation",) or user.must_change_password or not user.first_login_done:
        token = security.make_jwt({"typ": "setup", "sub": user.id}, timedelta(minutes=30))
        await _event(s, "success", request, user, geo_info=geo_info, new_device=new_device)
        return {"first_login_required": True, "setup_token": token, "login_id": user.login_id, "display_name": user.display_name}
    factors = (await s.scalars(select(MfaFactor).where(MfaFactor.user_id == user.id))).all()
    if not factors:
        token = security.make_jwt({"typ": "setup", "sub": user.id}, timedelta(minutes=30))
        return {"first_login_required": True, "setup_token": token, "login_id": user.login_id, "display_name": user.display_name,
                "reason": "mfa_enrolment"}
    methods = sorted({("totp" if f.type in ("totp", "hw_token") else f.type) for f in factors})
    await _event(s, "password_ok", request, user, geo_info=geo_info, new_device=new_device)
    return {"mfa_required": True, "mfa_token": mfa_challenge_token(user, device_hash, geo_info, new_device, ip), "methods": methods,
            "security_phrase": user.security_phrase, "display_name": user.display_name}


async def verify_factor(s: AsyncSession, user: User, code: str, method: str | None = None) -> bool:
    factors = (await s.scalars(select(MfaFactor).where(MfaFactor.user_id == user.id))).all()
    for f in factors:
        if method and method not in (f.type, "totp") and not (method == "hw_token" and f.type == "hw_token"):
            continue
        if f.type in ("totp", "hw_token") and f.secret_enc:
            ok, counter = security.verify_totp(security.decrypt(f.secret_enc), code, f.last_counter)
            if ok:
                f.last_used_at = utcnow()
                f.last_counter = counter
                return True
    return False


def _session_risk(geo_info: dict, new_device: bool, last_geo: dict | None) -> int:
    risk = 0
    if new_device:
        risk += 200
    if geo_info.get("bad_reputation"):
        risk += 300
    if last_geo and geo_info.get("country") != last_geo.get("country"):
        km = geo.distance_km(geo_info, last_geo) if last_geo.get("lat") is not None else 5000
        if km > 2000:
            risk += 300  # impossible travel
    hour = __import__("app.core.clock", fromlist=["clock"]).clock.bank_now().hour
    if hour < 6 or hour >= 22:
        risk += 50
    return min(risk, 1000)


async def create_session(s: AsyncSession, user: User, request: Request, device_hash: str, geo_info: dict, new_device: bool,
                         impersonated_by: str | None = None, case: str | None = None, ttl: timedelta | None = None) -> tuple[UserSession, str]:
    ip = client_ip(request)
    ua = request.headers.get("user-agent") or ""
    dev = await s.scalar(select(Device).where(Device.user_id == user.id, Device.fingerprint_hash == device_hash))
    last = await s.scalar(select(LoginEvent).where(LoginEvent.user_id == user.id, LoginEvent.outcome == "success").order_by(LoginEvent.at.desc()).limit(1))
    last_geo = last.geo_json if last and last.geo_json else None
    if dev is None:
        info = geo.parse_ua(ua)
        dev = Device(id=uuid7(), user_id=user.id, fingerprint_hash=device_hash, label=f"{info['browser']} on {info['os']}", info_json=info)
        s.add(dev)
        await s.flush()
    else:
        dev.last_seen = utcnow()
    company = await s.get(Company, user.company_id) if user.company_id else None
    allow_multi = bool((company.settings_json or {}).get("allow_multiple_sessions")) if company else False
    if not allow_multi and not impersonated_by:  # AUTH-05: single active session per user by default
        for old in (await s.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)))).all():
            old.revoked_at = utcnow()
    refresh = security.new_token(32)
    sess = UserSession(id=uuid7(), user_id=user.id, device_id=dev.id, ip=ip, geo_json=geo_info, last_seen_at=utcnow(), mfa_passed=True,
                       risk_score=0 if impersonated_by else _session_risk(geo_info, new_device, last_geo), refresh_hash=security.sha256(refresh),
                       impersonated_by=impersonated_by, impersonation_case=case, active_company_id=user.company_id,
                       expires_at=(utcnow() + ttl) if ttl else None)
    s.add(sess)
    user.last_login_at = utcnow()
    if not impersonated_by:
        s.add(LoginEvent(id=uuid7(), at=utcnow(), user_id=user.id, company_id=user.company_id, login_id=user.login_id, outcome="success",
                         ip=ip, user_agent=ua[:300], device_id=dev.id, geo_json=geo_info, new_device=new_device))
        if new_device and user.company_id and last:  # not the very first login
            await alerts.emit(s, "sec.new_device", user.company_id, user_id=user.id, title="New device sign-in",
                              body=f"Signed in from {dev.label} in {geo_info.get('city')}, {geo_info.get('country')} ({ip}). If this was not you, call us now.",
                              dedupe_key=f"newdev:{dev.id}")
    await s.flush()
    if not impersonated_by and user.user_type == "client":
        try:  # SAM-169..172: device signals, travel and the session policies run at sign-in; a fault in the monitor must never lock people out
            from app.session_intel import service as session_intel

            await session_intel.detect_at_login(s, sess, ua, last_geo, last.at if last and last.user_agent != "scenario" else None)  # simulator logins are not real travel
        except Exception:  # noqa: BLE001
            __import__("logging").getLogger("etreasury.session_intel").exception("session monitor failed at sign-in")
    return sess, refresh


def access_token(user: User, sess: UserSession) -> str:
    return security.make_jwt({"typ": "access", "sub": user.id, "sid": sess.id, "cid": sess.active_company_id})


async def mfa_verify(s: AsyncSession, request: Request, mfa_token: str, code: str, method: str | None, skip_factor: bool = False) -> tuple[User, UserSession, str]:
    """skip_factor is for MFA_REQUIRED=false: the password was already checked, so the challenge token alone opens the session."""
    claims = security.decode_jwt(mfa_token)
    if claims.get("typ") != "mfa":
        raise AppError("UNAUTHENTICATED")
    user = await s.get(User, claims["sub"])
    if user is None:
        raise AppError("UNAUTHENTICATED")
    if user.locked_until and user.locked_until > utcnow():
        raise AppError("ACCOUNT_LOCKED")
    if not skip_factor and not await verify_factor(s, user, code, method):
        user.failed_attempts += 1
        await _event(s, "mfa_failed", request, user)
        if user.failed_attempts >= MAX_FAILS:
            user.locked_until = utcnow() + timedelta(minutes=LOCK_MINUTES)
            user.failed_attempts = 0
        await s.commit()
        raise AppError("MFA_INVALID")
    user.failed_attempts = 0
    sess, refresh = await create_session(s, user, request, claims["dh"], claims.get("geo") or {}, bool(claims.get("nd")))
    await audit(s, None, "auth.login", "user", user.id, company_id=user.company_id, actor_user_id=user.id,
                actor_type="bank" if user.user_type == "bank" else "client", after={"session": sess.id, "ip": sess.ip, "risk": sess.risk_score})
    return user, sess, refresh


# ---- step-up (AUTH-03) --------------------------------------------------------------------------------------
STEP_UP_TTL = timedelta(minutes=5)


async def require_step_up(s: AsyncSession, request: Request, ctx: Any, purpose: str, context: dict | None = None) -> None:
    """Raise STEP_UP_REQUIRED unless a valid X-Step-Up-Token for this session exists."""
    if not settings.mfa_required:                                                                 # demo mode: no codes, so nothing to step up with
        return
    token = request.headers.get("x-step-up-token")
    if token:
        ch = await s.scalar(select(StepUpChallenge).where(StepUpChallenge.token == token, StepUpChallenge.session_id == ctx.session_id,
                                                          StepUpChallenge.user_id == ctx.user_id))
        if ch and ch.verified_at and utcnow() - ch.verified_at < STEP_UP_TTL:
            return
    ch = StepUpChallenge(id=uuid7(), user_id=ctx.user_id, session_id=ctx.session_id, purpose=purpose, expires_at=utcnow() + STEP_UP_TTL,
                         context_json=context or {})
    s.add(ch)
    await s.flush()
    # The error must survive rollback of the surrounding write transaction, so commit the challenge first.
    await s.commit()
    raise AppError("STEP_UP_REQUIRED", details={"challenge_id": ch.id, "purpose": purpose, **(context or {})})


async def complete_step_up(s: AsyncSession, ctx: Any, challenge_id: str, code: str) -> str:
    ch = await s.get(StepUpChallenge, challenge_id)
    if ch is None or ch.user_id != ctx.user_id or ch.session_id != ctx.session_id or ch.expires_at < utcnow():
        raise AppError("MFA_INVALID", "This confirmation expired. Start the action again.")
    user = await s.get(User, ctx.user_id)
    if not await verify_factor(s, user, code):
        raise AppError("MFA_INVALID")
    ch.verified_at = utcnow()
    ch.token = security.new_token(24)
    await audit(s, ctx, "auth.step_up", "user", ctx.user_id, after={"purpose": ch.purpose})
    return ch.token


def needs_step_up_amount(ctx: Any, amount) -> bool:  # noqa: ANN001
    thr = ctx.setting("step_up_threshold", 10000)
    return float(amount) >= float(thr)


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


async def unlocked_count(s: AsyncSession) -> int:
    return (await s.scalar(select(func.count()).select_from(User).where(and_(User.locked_until.is_not(None))))) or 0

