"""WebAuthn passkeys as an optional second factor (SPEC AUTH-02). Uses the `webauthn` library when installed
(pip install -e backend[passkeys]); otherwise endpoints answer UNSUPPORTED so the rest of the app is unaffected."""
from __future__ import annotations

import base64
import json
from datetime import timedelta

from cachetools import TTLCache
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.errors import AppError
from app.core.types import utcnow, uuid7
from app.models.identity import MfaFactor, User

_challenges: TTLCache = TTLCache(maxsize=1000, ttl=300)
RP_ID = "localhost"
ORIGIN = "http://localhost:5173"


def _lib():
    try:
        import webauthn  # noqa: F401
        return webauthn
    except ImportError as e:  # pragma: no cover
        raise AppError("UNSUPPORTED", "Passkeys need the optional 'webauthn' package. Install backend[passkeys].") from e


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


async def begin_registration(ctx) -> dict:  # noqa: ANN001
    w = _lib()
    from webauthn.helpers.structs import AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement

    opts = w.generate_registration_options(rp_id=RP_ID, rp_name="Demo Bank Treasury", user_id=ctx.user_id.encode(), user_name=ctx.user.login_id,
                                           user_display_name=ctx.user.display_name,
                                           authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.PREFERRED,
                                                                                                  user_verification=UserVerificationRequirement.PREFERRED))
    _challenges[f"reg:{ctx.user_id}"] = opts.challenge
    return json.loads(w.options_to_json(opts))


async def finish_registration(s: AsyncSession, ctx, body: dict) -> dict:  # noqa: ANN001
    w = _lib()
    ch = _challenges.pop(f"reg:{ctx.user_id}", None)
    if ch is None:
        raise AppError("MFA_INVALID", "The passkey request expired. Try again.")
    try:
        v = w.verify_registration_response(credential=body, expected_challenge=ch, expected_rp_id=RP_ID, expected_origin=ORIGIN)
    except Exception as e:  # noqa: BLE001
        raise AppError("MFA_INVALID", f"Passkey could not be verified: {e}") from e
    s.add(MfaFactor(id=uuid7(), user_id=ctx.user_id, type="webauthn", label=body.get("label", "Passkey"),
                    credential_json={"id": _b64u(v.credential_id), "public_key": _b64u(v.credential_public_key), "sign_count": v.sign_count}))
    return {"ok": True}


async def begin_authentication(s: AsyncSession, body: dict) -> dict:
    w = _lib()
    claims = security.decode_jwt(body["mfa_token"])
    user = await s.get(User, claims["sub"])
    creds = (await s.scalars(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.type == "webauthn"))).all()
    if not creds:
        raise AppError("MFA_INVALID", "No passkey is registered for this user.")
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor

    opts = w.generate_authentication_options(rp_id=RP_ID, allow_credentials=[PublicKeyCredentialDescriptor(id=_unb64u(c.credential_json["id"])) for c in creds])
    _challenges[f"auth:{user.id}"] = opts.challenge
    return json.loads(w.options_to_json(opts))


async def finish_authentication(s: AsyncSession, request, body: dict):  # noqa: ANN001
    from app.auth import service as auth

    w = _lib()
    claims = security.decode_jwt(body["mfa_token"])
    user = await s.get(User, claims["sub"])
    ch = _challenges.pop(f"auth:{user.id}", None)
    cred_id = body["credential"]["id"]
    f = next((c for c in (await s.scalars(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.type == "webauthn"))).all()
              if c.credential_json["id"] == cred_id), None)
    if ch is None or f is None:
        raise AppError("MFA_INVALID")
    try:
        v = w.verify_authentication_response(credential=body["credential"], expected_challenge=ch, expected_rp_id=RP_ID, expected_origin=ORIGIN,
                                             credential_public_key=_unb64u(f.credential_json["public_key"]),
                                             credential_current_sign_count=f.credential_json["sign_count"])
    except Exception as e:  # noqa: BLE001
        raise AppError("MFA_INVALID", f"Passkey could not be verified: {e}") from e
    f.credential_json = {**f.credential_json, "sign_count": v.new_sign_count}
    f.last_used_at = utcnow()
    sess, refresh = await auth.create_session(s, user, request, claims["dh"], claims.get("geo") or {}, bool(claims.get("nd")))
    return user, sess, refresh


_ = timedelta
