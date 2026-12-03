"""Identity, phase 28 (SPEC_BANK_ADMIN 4.1, 4.2).

Passkeys use ECDSA P-256 proof of possession: the server issues a challenge and checks a signature against the stored public key, which is the part of WebAuthn that matters for the demo
(the `webauthn` package is optional and not installed here, so attestation parsing is left out and said so in docs/DECISIONS.md). A simulated authenticator in the tests and at /dev/authenticator signs.
Push approvals show a number in the portal and three numbers in the authenticator; the user must pick the matching one."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml
from cachetools import TTLCache
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.core.config import settings
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.entitlements.catalog import STAFF_ROLES
from app.models.identity import Company, Device, LegalEntity, MfaFactor, User, UserSession
from app.models.identity2 import AccessFlag, AuthDecision, Authenticator, ElevationRequest, IdentitySetting, PushChallenge, RecoveryAttempt, StaffAttribute, StepUp
from app.policy import store
from app.session_intel import service as si

_challenges: TTLCache = TTLCache(maxsize=5000, ttl=300)
STEP_UP_MINUTES = 10
SENSITIVE = ("payment_approve", "payment_release", "payee_bank_change", "entitlement_change", "limit_change", "sensitive_export")
REGIONS = yaml.safe_load((Path(__file__).parent / "regions.yaml").read_text(encoding="utf-8"))["regions"]


# ---- crypto helpers ----------------------------------------------------------------------------------------------------------------------------
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify_signature(public_key_pem: str, message: bytes, signature_b64: str) -> bool:
    try:
        key = serialization.load_pem_public_key(public_key_pem.encode())
        sig = _unb64(signature_b64)
        if len(sig) == 64:  # browsers (Web Crypto) sign as r||s; Python libraries use DER
            from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

            sig = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
        key.verify(sig, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def check_public_key(pem: str) -> None:
    try:
        k = serialization.load_pem_public_key(pem.encode())
    except Exception:  # noqa: BLE001
        raise AppError("VALIDATION_ERROR", "That public key could not be read. Send an ECDSA P-256 key in PEM form.") from None
    if not isinstance(k, ec.EllipticCurvePublicKey) or k.curve.name != "secp256r1":
        raise AppError("VALIDATION_ERROR", "That public key could not be read. Send an ECDSA P-256 key in PEM form.")


def new_challenge(purpose: str, user_id: str, **extra) -> dict:
    cid, ch = uuid7(), _b64(secrets.token_bytes(32))
    _challenges[cid] = {"purpose": purpose, "user_id": user_id, "challenge": ch, **extra}
    return {"challenge_id": cid, "challenge": ch}


def take_challenge(cid: str, purpose: str, user_id: str) -> dict:
    c = _challenges.pop(cid, None)
    if not c or c["purpose"] != purpose or c["user_id"] != user_id:
        raise AppError("MFA_INVALID", "That request has expired. Start again.")
    return c


# ---- passkeys (SAM-188, 190, 192, 198) -----------------------------------------------------------------------------------------------------------
async def active_authenticators(s: AsyncSession, user_id: str, kind: str | None = None) -> list[Authenticator]:
    q = select(Authenticator).where(Authenticator.user_id == user_id, Authenticator.revoked_at.is_(None))
    if kind:
        q = q.where(Authenticator.kind == kind)
    return list((await s.scalars(q.order_by(Authenticator.created_at))).all())


def authenticator_dict(a: Authenticator) -> dict:
    return {"id": a.id, "kind": a.kind, "platform": a.platform, "label": a.label, "created_at": a.created_at.isoformat(), "last_used_at": a.last_used_at.isoformat() if a.last_used_at else None,
            "revoked_at": a.revoked_at.isoformat() if a.revoked_at else None, "bound_device": a.device_id}


async def _bind_device(s: AsyncSession, sess: UserSession | None) -> str | None:
    """SAM-192: registering a passkey or push device marks the device it was registered from as trusted."""
    if not sess or not sess.device_id:
        return None
    d = await s.get(Device, sess.device_id)
    if d:
        d.trusted = True
    return sess.device_id


async def register_passkey(s: AsyncSession, ctx, challenge_id: str, public_key_pem: str, signature: str, label: str, platform: str = "platform") -> Authenticator:
    check_public_key(public_key_pem)
    if platform not in ("platform", "roaming"):
        raise AppError("VALIDATION_ERROR", "Choose platform or roaming.")
    if not label.strip():
        raise AppError("VALIDATION_ERROR", "Give the passkey a name, for example Work laptop.")
    c = take_challenge(challenge_id, "passkey_register", ctx.user_id)
    if not verify_signature(public_key_pem, c["challenge"].encode(), signature):
        raise AppError("MFA_INVALID", "The passkey could not prove it holds the key. Try again.")
    sess = await s.get(UserSession, ctx.session_id)
    a = Authenticator(id=uuid7(), user_id=ctx.user_id, company_id=ctx.company_id, kind="passkey", platform=platform, label=label.strip()[:80], public_key_pem=public_key_pem, device_id=await _bind_device(s, sess))
    s.add(a)
    await s.flush()
    await audit(s, ctx, "auth.passkey_registered", "authenticator", a.id, after={"label": a.label, "platform": platform}, company_id=ctx.company_id)
    return a


async def assert_passkey(s: AsyncSession, user: User, challenge_id: str, authenticator_id: str, signature: str, purpose: str = "passkey_assert") -> Authenticator:
    c = take_challenge(challenge_id, purpose, user.id)
    a = await s.get(Authenticator, authenticator_id)
    if not a or a.user_id != user.id or a.kind != "passkey" or a.revoked_at:
        raise AppError("MFA_INVALID", "That passkey is not registered or was removed.")
    if not verify_signature(a.public_key_pem, c["challenge"].encode(), signature):
        raise AppError("MFA_INVALID", "The passkey could not be verified. Try again or use another sign-in method.")
    a.sign_count += 1
    a.last_used_at = utcnow()
    return a


async def revoke(s: AsyncSession, ctx, a: Authenticator, reason: str = "") -> Authenticator:
    if a.revoked_at:
        raise AppError("CONFLICT", "That one was already removed.")
    a.revoked_at, a.revoked_by = utcnow(), ctx.user_id
    await audit(s, ctx, f"auth.{a.kind}_revoked", "authenticator", a.id, after={"label": a.label}, reason=reason or None, company_id=a.company_id)
    return a


async def revoke_all(s: AsyncSession, ctx, user_id: str, kind: str | None, reason: str) -> int:
    n = 0
    for a in await active_authenticators(s, user_id, kind):
        await revoke(s, ctx, a, reason)
        n += 1
    return n


# ---- push approvals (SAM-189) -----------------------------------------------------------------------------------------------------------------
async def pair_begin(s: AsyncSession, ctx) -> dict:
    code = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(8))
    _challenges[f"pair:{code}"] = {"purpose": "pair", "user_id": ctx.user_id, "company_id": ctx.company_id, "session_id": ctx.session_id}
    return {"code": code, "qr": f"etreasury://pair?code={code}", "expires_in": 300}


async def pair_finish(s: AsyncSession, code: str, public_key_pem: str, label: str) -> Authenticator:
    check_public_key(public_key_pem)
    c = _challenges.pop(f"pair:{code.strip().upper()}", None)
    if not c:
        raise AppError("NOT_FOUND", "That pairing code is not valid or has expired. Show a new code in the portal.")
    sess = await s.get(UserSession, c["session_id"])
    a = Authenticator(id=uuid7(), user_id=c["user_id"], company_id=c["company_id"], kind="push", platform="platform", label=(label or "Phone").strip()[:80], public_key_pem=public_key_pem, device_id=await _bind_device(s, sess))
    s.add(a)
    await s.flush()
    await audit(s, None, "auth.push_paired", "authenticator", a.id, after={"label": a.label}, company_id=a.company_id, actor_type="client", actor_user_id=a.user_id)
    return a


async def push_request(s: AsyncSession, ctx, purpose: str, payload: dict | None = None) -> PushChallenge:
    if not await active_authenticators(s, ctx.user_id, "push"):
        raise AppError("CONFLICT", "No phone is paired. Pair one in Security settings first.")
    n = 10 + secrets.randbelow(90)
    decoys: list[int] = []
    while len(decoys) < 2:
        d = 10 + secrets.randbelow(90)
        if d != n and d not in decoys:
            decoys.append(d)
    pc = PushChallenge(id=uuid7(), user_id=ctx.user_id, company_id=ctx.company_id, session_id=ctx.session_id, purpose=purpose, payload_json=payload or {}, number=n, decoys_json=decoys,
                       expires_at=utcnow() + timedelta(minutes=2))
    s.add(pc)
    await s.flush()
    await audit(s, ctx, "auth.push_requested", "push_challenge", pc.id, after={"purpose": purpose}, company_id=ctx.company_id)
    return pc


async def push_pending(s: AsyncSession, authenticator_id: str) -> list[dict]:
    """What the authenticator shows: the details being approved and three numbers in a fixed shuffled order (never the portal's number alone)."""
    a = await s.get(Authenticator, authenticator_id)
    if not a or a.kind != "push" or a.revoked_at:
        raise AppError("NOT_FOUND", "This device is not paired.")
    rows = (await s.scalars(select(PushChallenge).where(PushChallenge.user_id == a.user_id, PushChallenge.status == "pending", PushChallenge.expires_at > utcnow()))).all()
    out = []
    for r in rows:
        opts = sorted([r.number, *r.decoys_json], key=lambda x: hashlib.sha256(f"{r.id}{x}".encode()).hexdigest())
        out.append({"id": r.id, "purpose": r.purpose, "details": r.payload_json, "options": opts})
    return out


def push_message(challenge_id: str, number: int, approve: bool) -> bytes:
    return f"{challenge_id}:{number}:{'approve' if approve else 'deny'}".encode()


async def push_respond(s: AsyncSession, authenticator_id: str, challenge_id: str, number: int, approve: bool, signature: str) -> PushChallenge:
    a = await s.get(Authenticator, authenticator_id)
    pc = await s.get(PushChallenge, challenge_id)
    if not a or a.kind != "push" or a.revoked_at or not pc or pc.user_id != a.user_id:
        raise AppError("NOT_FOUND", "This approval was not found for this device.")
    if pc.status != "pending":
        raise AppError("CONFLICT", f"This approval is already {pc.status}.")
    if pc.expires_at < utcnow():
        pc.status = "expired"
        raise AppError("CONFLICT", "This approval expired. Ask for a new one.")
    if not verify_signature(a.public_key_pem, push_message(challenge_id, number, approve), signature):
        raise AppError("MFA_INVALID", "The approval could not be verified.")
    pc.answered_at, pc.authenticator_id = utcnow(), a.id
    a.last_used_at = utcnow()
    if not approve:
        pc.status = "denied"
    elif number != pc.number:  # picking the wrong number is treated as a deny and recorded: it is what an attacker pushing prompts looks like
        pc.status = "mismatch"
    else:
        pc.status = "approved"
    await audit(s, None, f"auth.push_{pc.status}", "push_challenge", pc.id, after={"purpose": pc.purpose}, company_id=pc.company_id, actor_type="client", actor_user_id=pc.user_id)
    return pc


async def push_status(s: AsyncSession, ctx, challenge_id: str) -> PushChallenge:
    pc = await s.get(PushChallenge, challenge_id)
    if not pc or pc.user_id != ctx.user_id:
        raise AppError("NOT_FOUND", "Approval not found.")
    if pc.status == "pending" and pc.expires_at < utcnow():
        pc.status = "expired"
    if pc.status == "approved" and pc.purpose == "step_up":
        await grant_step_up(s, ctx.session_id, ctx.user_id, "push_number_match")
    return pc


# ---- adaptive authentication (SAM-193, 196, 197) -----------------------------------------------------------------------------------------------
async def grant_step_up(s: AsyncSession, session_id: str, user_id: str, method: str) -> StepUp:
    existing = await s.scalar(select(StepUp).where(StepUp.session_id == session_id, StepUp.expires_at > utcnow()).limit(1))
    if existing and existing.method == method:
        return existing
    x = StepUp(id=uuid7(), session_id=session_id, user_id=user_id, method=method, expires_at=utcnow() + timedelta(minutes=STEP_UP_MINUTES))
    s.add(x)
    await s.flush()
    return x


async def stepped_up(s: AsyncSession, session_id: str) -> StepUp | None:
    return await s.scalar(select(StepUp).where(StepUp.session_id == session_id, StepUp.expires_at > utcnow()).order_by(StepUp.at.desc()).limit(1))


async def recovered_recently(s: AsyncSession, user_id: str, hours: int = 24) -> bool:
    cut = utcnow() - timedelta(hours=hours)
    return bool(await s.scalar(select(RecoveryAttempt.id).where(RecoveryAttempt.user_id == user_id, RecoveryAttempt.status == "done", RecoveryAttempt.completed_at >= cut).limit(1)))


async def auth_strength(s: AsyncSession, session_id: str) -> str:
    """The strength of this session for ENT-07: the step-up method if there is one, else a one-time code."""
    st = await stepped_up(s, session_id)
    return st.method if st else "totp"


async def adaptive_check(s: AsyncSession, ctx, action: str) -> dict:
    if action not in SENSITIVE:
        raise AppError("VALIDATION_ERROR", "Choose one of: " + ", ".join(SENSITIVE) + ".")
    sess = await s.get(UserSession, ctx.session_id)
    score = await si.score_session(s, sess)
    st = await stepped_up(s, ctx.session_id)
    facts = {"action": action, "session_risk": score["overall"], "stepped_up": st is not None, "has_passkey": bool(await active_authenticators(s, ctx.user_id, "passkey")),
             "has_push": bool(await active_authenticators(s, ctx.user_id, "push")), "recovered_recently": await recovered_recently(s, ctx.user_id)}
    d = await store.decide(s, "session.adaptive_auth", facts, "session", ctx.session_id)
    obl = {o["type"]: o for o in d.obligations}
    decision = {"allow": "allow", "deny": "block", "hold": "hold", "step_up": "step_up_" + ("passkey" if obl.get("step_up", {}).get("method") == "passkey" else "push")}.get(d.decision, d.decision)
    row = AuthDecision(id=uuid7(), user_id=ctx.user_id, company_id=ctx.company_id, session_id=ctx.session_id, action=action, decision=decision, reasons_json=d.reasons, facts_json=facts)
    s.add(row)
    return {"decision": decision, "reasons": d.reasons, "hold_hours": obl.get("hold", {}).get("hours"), "session_risk": score["overall"], "stepped_up_with": st.method if st else None}


async def enforce(s: AsyncSession, ctx, action: str) -> None:
    """For any sensitive endpoint: raise the plain error unless the adaptive decision is allow."""
    r = await adaptive_check(s, ctx, action)
    if r["decision"] == "allow":
        return
    msg = {"hold": f"For your safety this is held for {r['hold_hours'] or 24} hours after an account recovery.", "block": r["reasons"][0] if r["reasons"] else "This action is blocked."}.get(r["decision"], (r["reasons"] or ["Please confirm it is you."])[0])
    raise AppError("STEP_UP_REQUIRED" if r["decision"].startswith("step_up") else "FORBIDDEN", msg)


async def history(s: AsyncSession, user_id: str, limit: int = 100) -> list[dict]:
    """SAM-198: view authentication history for a user."""
    from app.models.identity import LoginEvent

    out: list[dict] = []
    for e in (await s.scalars(select(LoginEvent).where(LoginEvent.user_id == user_id).order_by(LoginEvent.at.desc()).limit(limit))).all():
        out.append({"at": e.at.isoformat(), "kind": "login", "outcome": e.outcome, "ip": e.ip, "detail": "new device" if e.new_device else ""})
    for d in (await s.scalars(select(AuthDecision).where(AuthDecision.user_id == user_id).order_by(AuthDecision.at.desc()).limit(limit))).all():
        out.append({"at": d.at.isoformat(), "kind": "adaptive", "outcome": d.decision, "ip": None, "detail": f"{d.action}: {'; '.join(d.reasons_json)}"})
    for p in (await s.scalars(select(PushChallenge).where(PushChallenge.user_id == user_id).order_by(PushChallenge.created_at.desc()).limit(limit))).all():
        out.append({"at": p.created_at.isoformat(), "kind": "push", "outcome": p.status, "ip": None, "detail": p.purpose})
    return sorted(out, key=lambda x: x["at"], reverse=True)[:limit]


# ---- hardware token sunset (SAM-191) ---------------------------------------------------------------------------------------------------------
async def _setting(s: AsyncSession, key: str) -> IdentitySetting:
    r = await s.scalar(select(IdentitySetting).where(IdentitySetting.key == key))
    if r is None:
        r = IdentitySetting(id=uuid7(), key=key, value_json={})
        s.add(r)
        await s.flush()
    return r


async def sunset_get(s: AsyncSession) -> dict:
    return (await _setting(s, "hw_token.sunset")).value_json or {}


async def sunset_set(s: AsyncSession, ctx, issue_blocked_from: str | None, company_dates: dict | None) -> dict:
    r = await _setting(s, "hw_token.sunset")
    val = dict(r.value_json or {})
    for v in [issue_blocked_from, *(company_dates or {}).values()]:
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise AppError("VALIDATION_ERROR", "Use dates like 2027-03-31.") from None
    if issue_blocked_from is not None:
        val["issue_blocked_from"] = issue_blocked_from
    if company_dates:
        val["companies"] = {**val.get("companies", {}), **company_dates}
    await audit(s, ctx, "config.token_sunset_changed", "identity_setting", r.id, before=r.value_json, after=val, reason="Hardware token sunset")
    r.value_json = val
    return val


async def token_issue_allowed(s: AsyncSession, today: date | None = None) -> tuple[bool, str]:
    cfg = await sunset_get(s)
    d = cfg.get("issue_blocked_from")
    if d and (today or utcnow().date()) >= date.fromisoformat(d):
        return False, f"New hardware tokens are no longer issued after {d}. Invite the user to enroll a passkey instead."
    return True, ""


async def token_holders(s: AsyncSession) -> list[dict]:
    cfg = await sunset_get(s)
    rows = (await s.execute(select(Company.id, Company.name, func.count(User.id)).join(User, User.company_id == Company.id).join(MfaFactor, MfaFactor.user_id == User.id)
                            .where(MfaFactor.type == "hw_token").group_by(Company.id, Company.name).order_by(func.count(User.id).desc()))).all()
    out = []
    for cid, name, n in rows:
        pk = await s.scalar(select(func.count(func.distinct(Authenticator.user_id))).join(User, User.id == Authenticator.user_id).where(User.company_id == cid, Authenticator.kind == "passkey", Authenticator.revoked_at.is_(None)))
        out.append({"company_id": cid, "company": name, "token_holders": n, "with_passkey": pk or 0, "sunset": cfg.get("companies", {}).get(cid) or cfg.get("issue_blocked_from")})
    return out


async def adoption(s: AsyncSession) -> dict:
    users = await s.scalar(select(func.count(User.id)).where(User.user_type == "client", User.status == "active")) or 0
    pk = await s.scalar(select(func.count(func.distinct(Authenticator.user_id))).where(Authenticator.kind == "passkey", Authenticator.revoked_at.is_(None))) or 0
    push = await s.scalar(select(func.count(func.distinct(Authenticator.user_id))).where(Authenticator.kind == "push", Authenticator.revoked_at.is_(None))) or 0
    hw = await s.scalar(select(func.count(func.distinct(MfaFactor.user_id))).where(MfaFactor.type == "hw_token")) or 0
    return {"active_users": users, "passkey_users": pk, "push_users": push, "token_users": hw, "passkey_share_pct": round(100 * pk / users, 1) if users else 0.0}


# ---- self-service recovery (SAM-195, 196) --------------------------------------------------------------------------------------------------------
def _code(user: User, channel: str) -> str:
    return f"{int(hashlib.sha256((user.id + channel + 'recovery' + settings.secret_key).encode()).hexdigest()[:8], 16) % 10**6:06d}"


def id_check(id_image: str) -> dict:
    """FI-151 (simulated): `ID|Full Name` reads as a good document, `ID-BLURRY|...` is unreadable, anything else is not an ID."""
    if id_image.startswith("ID-BLURRY|"):
        return {"ok": False, "reason": "The ID photo is too blurry to read."}
    if id_image.startswith("ID|") and len(id_image) > 3:
        return {"ok": True, "name": id_image[3:]}
    return {"ok": False, "reason": "That does not look like a government ID."}


def liveness_check(selfie: str) -> dict:
    """`SELFIE|live` passes, `SELFIE|photo` is a photo of a photo."""
    if selfie == "SELFIE|live":
        return {"ok": True}
    return {"ok": False, "reason": "The selfie did not pass the liveness check."}


async def _recovery_user(s: AsyncSession, company_id: str | None, login_id: str) -> User | None:
    from app.auth import service as auth

    u, _co = await auth.find_user(s, company_id, login_id, False)
    return u if u and u.user_type == "client" else None


async def recovery_start(s: AsyncSession, company_id: str | None, login_id: str) -> dict:
    """The answer never says whether the user exists (the same shape and message either way)."""
    u = await _recovery_user(s, company_id, login_id)
    same = {"message": "If that user can recover by themselves, we sent a code to their email and phone.", "dev_codes": None}
    if u is None:
        return {**same, "id": uuid7()}
    co = await s.get(Company, u.company_id)
    if (co.settings_json or {}).get("self_service_recovery") is False:
        a = RecoveryAttempt(id=uuid7(), user_id=u.id, company_id=u.company_id, status="escalated", failure="Self-service recovery is turned off for this company.", steps_json={})
        s.add(a)
        await s.flush()
        await audit(s, None, "auth.recovery_escalated", "recovery_attempt", a.id, after={"why": "turned_off"}, company_id=u.company_id, actor_type="client", actor_user_id=u.id)
        return {**same, "id": a.id}
    a = RecoveryAttempt(id=uuid7(), user_id=u.id, company_id=u.company_id, status="started", steps_json={})
    s.add(a)
    await s.flush()
    await audit(s, None, "auth.recovery_started", "recovery_attempt", a.id, company_id=u.company_id, actor_type="client", actor_user_id=u.id)
    return {**same, "id": a.id, "dev_codes": {"email": _code(u, "email"), "sms": _code(u, "sms")} if settings.env == "dev" else None}


async def _escalate(s: AsyncSession, a: RecoveryAttempt, why: str) -> None:
    a.status, a.failure = "escalated", why
    await audit(s, None, "auth.recovery_escalated", "recovery_attempt", a.id, after={"why": why}, company_id=a.company_id, actor_type="client", actor_user_id=a.user_id)


async def recovery_verify(s: AsyncSession, attempt_id: str, email_code: str, sms_code: str, id_image: str, selfie: str) -> dict:
    a = await s.get(RecoveryAttempt, attempt_id)
    if not a or a.status != "started":
        raise AppError("NOT_FOUND", "That recovery was not found or is already finished. Start again.")
    u = await s.get(User, a.user_id)
    steps = {}
    if email_code != _code(u, "email") or sms_code != _code(u, "sms"):
        steps["codes"] = False
        a.steps_json = steps
        await _escalate(s, a, "The email or phone code was not right.")
        return {"status": "escalated", "message": "We could not verify you. The support desk has your request and will contact you."}
    steps["codes"] = True
    idr, live = id_check(id_image), liveness_check(selfie)
    steps["id"], steps["liveness"] = idr["ok"], live["ok"]
    if not idr["ok"] or not live["ok"]:
        a.steps_json = steps
        await _escalate(s, a, idr.get("reason") if not idr["ok"] else live["reason"])
        return {"status": "escalated", "message": "We could not verify you. The support desk has your request and will contact you."}
    from app.onboarding.providers import name_matches

    steps["name_match"] = name_matches(idr["name"], u.display_name)
    a.steps_json = steps
    if not steps["name_match"]:
        await _escalate(s, a, "The name on the ID does not match the user record.")
        return {"status": "escalated", "message": "We could not verify you. The support desk has your request and will contact you."}
    a.status, a.enroll_token = "enroll", secrets.token_urlsafe(24)
    if u.status == "locked":
        u.status = "active"
    u.failed_attempts, u.locked_until = 0, None
    await audit(s, None, "auth.recovery_verified", "recovery_attempt", a.id, after=steps, company_id=a.company_id, actor_type="client", actor_user_id=u.id)
    return {"status": "enroll", "enroll_token": a.enroll_token, "message": "You are verified. Now set up a new passkey."}


async def recovery_enroll(s: AsyncSession, attempt_id: str, enroll_token: str, public_key_pem: str, label: str, challenge_id: str, signature: str) -> dict:
    a = await s.get(RecoveryAttempt, attempt_id)
    if not a or a.status != "enroll" or not secrets.compare_digest(a.enroll_token or "", enroll_token or ""):
        raise AppError("NOT_FOUND", "That recovery was not found or is already finished. Start again.")
    check_public_key(public_key_pem)
    c = take_challenge(challenge_id, "recovery_enroll", a.user_id)
    if not verify_signature(public_key_pem, c["challenge"].encode(), signature):
        raise AppError("MFA_INVALID", "The passkey could not prove it holds the key. Try again.")
    for old in await active_authenticators(s, a.user_id):  # recovery replaces what was there: the old ones may be on a lost device
        old.revoked_at = utcnow()
    s.add(Authenticator(id=uuid7(), user_id=a.user_id, company_id=a.company_id, kind="passkey", platform="platform", label=(label or "Recovered passkey")[:80], public_key_pem=public_key_pem))
    a.status, a.completed_at, a.enroll_token = "done", utcnow(), None
    await audit(s, None, "auth.recovery_done", "recovery_attempt", a.id, company_id=a.company_id, actor_type="client", actor_user_id=a.user_id)
    return {"status": "done", "message": "Your passkey is set up. For 24 hours, bank detail changes, limit increases and large releases wait for a second check."}


# ---- staff attributes and scope (SAM-202, ENT-30..33) ------------------------------------------------------------------------------------------
async def staff_attr(s: AsyncSession, user_id: str) -> StaffAttribute | None:
    return await s.scalar(select(StaffAttribute).where(StaffAttribute.user_id == user_id))


async def set_staff_attr(s: AsyncSession, ctx, user_id: str, body: dict) -> StaffAttribute:
    u = await s.get(User, user_id)
    if not u or u.user_type != "bank":
        raise AppError("NOT_FOUND", "Staff member not found.")
    allowed = {"region", "segment", "institution", "team", "clearance", "employment_status", "on_shift", "device_managed", "network_zone", "training_json", "job_profile", "manager_id"}
    bad = set(body) - allowed
    if bad:
        raise AppError("VALIDATION_ERROR", f"Unknown attribute: {', '.join(sorted(bad))}.")
    if body.get("region") not in (None, "") and body["region"] not in REGIONS:
        raise AppError("VALIDATION_ERROR", "Choose a region: " + ", ".join(REGIONS) + ".")
    if "clearance" in body and not (isinstance(body["clearance"], int) and 1 <= body["clearance"] <= 5):
        raise AppError("VALIDATION_ERROR", "Clearance is a whole number from 1 to 5.")
    a = await staff_attr(s, user_id) or StaffAttribute(id=uuid7(), user_id=user_id)
    before = {k: getattr(a, k, None) for k in body}
    s.add(a)
    for k, v in body.items():
        setattr(a, k, v or None if k in ("region", "segment", "team", "institution") else v)
    await s.flush()
    await audit(s, ctx, "entitlement.staff_attributes_changed", "staff_attribute", a.id, before=before, after=body, reason="Staff attributes", company_id=None)
    from app.entitlements import service as ents

    ents.invalidate(user_id)
    return a


async def company_scope_for(s: AsyncSession, attrs: StaffAttribute | None) -> list[str] | None:
    """ENT-31/32: companies the staff member may see by region and segment. None means no attribute restriction. Pushed into every query through staff_scope()."""
    if attrs is None or not (attrs.region or attrs.segment):
        return None
    q = select(Company.id)
    if attrs.region:
        q = q.where(Company.id.in_(select(LegalEntity.company_id).where(LegalEntity.country.in_(REGIONS[attrs.region]))))  # a company is in a region when any of its legal entities is
    if attrs.segment:
        q = q.where(Company.segment == attrs.segment)
    ids = list((await s.scalars(q)).all())
    return ids or ["no-company"]  # an empty list must never read as everything


async def staff_access(s: AsyncSession, ctx, perm: str, company_id: str | None = None, vip: bool = False) -> dict:
    """ENT-32 and ENT-13: the attribute rules for a staff action, with each rule shown as passed or failed."""
    a = await staff_attr(s, ctx.user_id)
    facts = {"perm": perm, "on_shift": a.on_shift if a else True, "device_managed": a.device_managed if a else True, "network_zone": a.network_zone if a else "bank",
             "clearance": a.clearance if a else 1, "vip": vip, "employment_status": a.employment_status if a else "active", "unmask": perm == "bo.research.unmask"}
    scope = await company_scope_for(s, a)
    facts["in_scope"] = company_id is None or scope is None or company_id in scope
    d = await store.decide(s, "session.staff_access", facts, "staff", ctx.user_id)
    return {"decision": d.decision, "reasons": d.reasons, "checks": [{"rule": r, "passed": d.decision == "allow" or r != d.matched_rule} for r in (d.matched_rules or [])], "facts": facts}


# ---- just-in-time elevation (SAM-206) -------------------------------------------------------------------------------------------------------------
HIGH_POWER = {"platform_admin", "sam_super_admin"}


async def request_elevation(s: AsyncSession, ctx, role: str, minutes: int, reason: str, case_no: str, company_id: str | None) -> ElevationRequest:
    if role not in STAFF_ROLES:
        raise AppError("VALIDATION_ERROR", "Choose a staff role: " + ", ".join(sorted(STAFF_ROLES)) + ".")
    if role == ctx.user.staff_role:
        raise AppError("VALIDATION_ERROR", "You already have that role.")
    if len(reason.strip()) < 10 or not case_no.strip():
        raise AppError("VALIDATION_ERROR", "Give a reason of at least 10 characters and a case number.")
    a = await staff_attr(s, ctx.user_id)
    d = await store.decide(s, "session.staff_elevation", {"minutes": minutes, "employment_status": a.employment_status if a else "active", "has_company_scope": bool(company_id), "role_power": "high" if role in HIGH_POWER else "low"}, "staff", ctx.user_id)
    r = ElevationRequest(id=uuid7(), user_id=ctx.user_id, role=role, scope_company_id=company_id, reason=reason.strip(), case_no=case_no.strip(), minutes=minutes, policy_reasons_json=d.reasons)
    if d.decision == "deny":
        r.status = "rejected"
    elif d.decision == "allow":
        r.status, r.starts_at, r.expires_at = "active", utcnow(), utcnow() + timedelta(minutes=minutes)
    s.add(r)
    await s.flush()
    await audit(s, ctx, f"entitlement.elevation_{r.status if r.status != 'pending' else 'requested'}", "elevation_request", r.id, after={"role": role, "minutes": minutes, "case": case_no}, reason=reason, company_id=company_id)
    from app.entitlements import service as ents

    ents.invalidate(ctx.user_id)
    if r.status == "rejected":
        raise AppError("FORBIDDEN", d.reasons[0] if d.reasons else "That elevation is not allowed.")
    return r


async def decide_elevation(s: AsyncSession, ctx, r: ElevationRequest, approve: bool) -> ElevationRequest:
    if r.status != "pending":
        raise AppError("CONFLICT", f"This request is already {r.status}.")
    if r.user_id == ctx.user_id:
        raise AppError("FORBIDDEN", "A second person must decide this request.")
    r.decided_by = ctx.user_id
    if approve:
        r.status, r.starts_at, r.expires_at = "active", utcnow(), utcnow() + timedelta(minutes=r.minutes)
    else:
        r.status = "rejected"
    await audit(s, ctx, f"entitlement.elevation_{'approved' if approve else 'rejected'}", "elevation_request", r.id, after={"role": r.role}, company_id=r.scope_company_id)
    from app.entitlements import service as ents

    ents.invalidate(r.user_id)
    return r


async def active_elevations(s: AsyncSession, user_id: str) -> list[ElevationRequest]:
    now = utcnow()
    return list((await s.scalars(select(ElevationRequest).where(ElevationRequest.user_id == user_id, ElevationRequest.status == "active", ElevationRequest.expires_at > now))).all())


async def end_elevation(s: AsyncSession, ctx, r: ElevationRequest) -> ElevationRequest:
    if r.status != "active":
        raise AppError("CONFLICT", f"This elevation is {r.status}.")
    if r.user_id != ctx.user_id and "bo.access.review" not in ctx.ent.perms:
        raise AppError("FORBIDDEN", "Only the person elevated or an access reviewer can end it.")
    r.status, r.expires_at = "ended", utcnow()
    await audit(s, ctx, "entitlement.elevation_ended", "elevation_request", r.id, after={"role": r.role}, company_id=r.scope_company_id)
    from app.entitlements import service as ents

    ents.invalidate(r.user_id)
    return r


async def expire_elevations(s: AsyncSession) -> int:
    n = 0
    for r in (await s.scalars(select(ElevationRequest).where(ElevationRequest.status == "active", ElevationRequest.expires_at <= utcnow()))).all():
        r.status = "expired"
        n += 1
        from app.entitlements import service as ents

        ents.invalidate(r.user_id)
    return n


# ---- automatic access certification (SAM-204, 205) --------------------------------------------------------------------------------------------
SOD_PAIRS = [("bo.fileops.config", "bo.fileops.approve"), ("bo.clients.edit", "bo.clients.approve"), ("bo.hierarchy.edit", "bo.hierarchy.approve"), ("bo.onboarding.work", "bo.onboarding.activate")]


async def _open_flag(s: AsyncSession, user_id: str, kind: str, detail: dict) -> AccessFlag | None:
    if await s.scalar(select(AccessFlag.id).where(AccessFlag.user_id == user_id, AccessFlag.kind == kind, AccessFlag.status.in_(("open", "claimed")))):
        return None
    f = AccessFlag(id=uuid7(), user_id=user_id, kind=kind, detail_json=detail)
    s.add(f)
    return f


async def scan_access(s: AsyncSession, today: date | None = None, dormant_days: int = 90) -> dict:
    """BJ-38. Orphaned (no active HR status), dormant, excess against peers, toxic combinations, expired training."""
    today = today or utcnow().date()
    staff = (await s.scalars(select(User).where(User.user_type == "bank", User.status == "active"))).all()
    attrs = {a.user_id: a for a in (await s.scalars(select(StaffAttribute))).all()}
    by_profile: dict[str, list[set[str]]] = {}
    for u in staff:
        p = (attrs.get(u.id).job_profile if attrs.get(u.id) else None) or u.staff_role or ""
        by_profile.setdefault(p, []).append(set(STAFF_ROLES.get(u.staff_role or "", [])))
    out = {"orphaned": 0, "dormant": 0, "excess": 0, "toxic": 0, "training": 0}
    for u in staff:
        a = attrs.get(u.id)
        perms = set(STAFF_ROLES.get(u.staff_role or "", []))
        if a and a.employment_status != "active":
            if await _open_flag(s, u.id, "orphaned", {"employment_status": a.employment_status, "login": u.login_id}):
                out["orphaned"] += 1
        last = u.last_login_at
        if last and (utcnow() - last).days > dormant_days:
            if await _open_flag(s, u.id, "dormant", {"days": (utcnow() - last).days}):
                out["dormant"] += 1
        p = (a.job_profile if a else None) or u.staff_role or ""
        peers = by_profile.get(p, [])
        if len(peers) >= 3:
            common = set.intersection(*peers) if peers else set()
            share = {x: sum(x in pp for pp in peers) / len(peers) for x in perms}
            extra = sorted(x for x, sh in share.items() if sh <= 0.25 and x not in common)
            if extra and await _open_flag(s, u.id, "excess", {"permissions": extra, "peers": len(peers) - 1}):
                out["excess"] += 1
        for x, y in SOD_PAIRS:
            if x in perms and y in perms and u.staff_role != "platform_admin":
                if await _open_flag(s, u.id, "toxic", {"pair": [x, y]}):
                    out["toxic"] += 1
                break
        for name, exp in ((a.training_json if a else {}) or {}).items():
            if exp and date.fromisoformat(exp) < today:
                if await _open_flag(s, u.id, "training", {"certification": name, "expired": exp}):
                    out["training"] += 1
    return out


async def auto_disable_orphans(s: AsyncSession, hours: int = 24) -> int:
    """SAM-204: an orphaned account nobody claimed within 24 hours is disabled. A person can claim it first."""
    n = 0
    cut = utcnow() - timedelta(hours=hours)
    for f in (await s.scalars(select(AccessFlag).where(AccessFlag.kind == "orphaned", AccessFlag.status == "open", AccessFlag.opened_at <= cut))).all():
        u = await s.get(User, f.user_id)
        if u and u.status == "active":
            u.status = "disabled"
            f.status, f.decided_at = "auto_disabled", utcnow()
            await audit(s, None, "entitlement.orphan_disabled", "user", u.id, after={"login": u.login_id}, reason="Orphaned account not claimed in 24 hours", actor_type="system")
            n += 1
    return n


def _business_days_between(a: datetime, b: datetime) -> int:
    d, n = a.date(), 0
    while d < b.date():
        d += timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


async def escalate_and_revoke(s: AsyncSession) -> dict:
    """SAM-205: lines nobody actioned escalate after 5 business days and are revoked after 10."""
    now, esc, rev = utcnow(), 0, 0
    for f in (await s.scalars(select(AccessFlag).where(AccessFlag.status.in_(("open", "claimed"))))).all():
        days = _business_days_between(f.opened_at, now)
        if days >= 10 and f.kind != "orphaned":
            f.status, f.decided_at = "revoked", now
            u = await s.get(User, f.user_id)
            if u and f.kind in ("dormant", "excess", "toxic"):
                u.staff_role = None if f.kind != "excess" else u.staff_role
            await audit(s, None, "entitlement.access_flag_auto_revoked", "access_flag", f.id, after={"kind": f.kind}, reason="Not actioned in 10 business days", actor_type="system")
            rev += 1
        elif days >= 5 and not f.escalated_at:
            f.escalated_at = now
            esc += 1
    return {"escalated": esc, "revoked": rev}


async def decide_flag(s: AsyncSession, ctx, f: AccessFlag, decision: str) -> AccessFlag:
    if f.status not in ("open", "claimed"):
        raise AppError("CONFLICT", f"This line is already {f.status}.")
    if decision not in ("certify", "revoke", "claim"):
        raise AppError("VALIDATION_ERROR", "Choose certify, revoke or claim.")
    if f.user_id == ctx.user_id and decision != "revoke":
        raise AppError("FORBIDDEN", "You cannot certify your own access.")
    if decision == "claim":
        f.status = "claimed"
    else:
        f.status, f.decided_by, f.decided_at = ("certified" if decision == "certify" else "revoked"), ctx.user_id, utcnow()
        if decision == "revoke":
            u = await s.get(User, f.user_id)
            if u:
                if f.kind == "orphaned":
                    u.status = "disabled"
                elif f.kind in ("toxic", "excess", "dormant"):
                    u.staff_role = None
                from app.entitlements import service as ents

                ents.invalidate(u.id)
    await audit(s, ctx, f"entitlement.access_flag_{f.status}", "access_flag", f.id, after={"kind": f.kind, "decision": decision}, reason=f"Access certification: {decision}")
    return f


async def flag_view(s: AsyncSession, f: AccessFlag) -> dict:
    u = await s.get(User, f.user_id)
    a = await staff_attr(s, f.user_id)
    return {"id": f.id, "kind": f.kind, "status": f.status, "detail": f.detail_json, "user": u.display_name if u else None, "login": u.login_id if u else None, "role": u.staff_role if u else None,
            "manager_id": a.manager_id if a else None, "opened_at": f.opened_at.isoformat(), "escalated": bool(f.escalated_at), "last_login_at": u.last_login_at.isoformat() if u and u.last_login_at else None}
