"""Password hashing (Argon2id), JWT, TOTP, Fernet encryption of account numbers. Local libs; no HSM (SPEC 1.1)."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet

from app.core.config import settings
from app.core.errors import AppError

_ph = PasswordHasher()  # Argon2id by default
# TODO(production): move SECRET_KEY / FERNET_KEY into an HSM / KMS-backed key service.
_fernet = Fernet(settings.fernet_key.encode())
ACCESS_TTL = timedelta(minutes=15)
ALGO = "HS256"

_COMMON = set((Path(__file__).resolve().parents[1] / "auth" / "common_passwords.txt").read_text(encoding="utf-8").split()) \
    if (Path(__file__).resolve().parents[1] / "auth" / "common_passwords.txt").exists() else set()


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def check_password_policy(pw: str, login_id: str = "") -> list[str]:
    """AUTH-04: min 12 chars + breach check against a bundled list of common passwords."""
    problems = []
    if len(pw) < 12:
        problems.append("Use at least 12 characters.")
    if pw.lower() in _COMMON or re.sub(r"[^a-z]", "", pw.lower()) in _COMMON:
        problems.append("This password appears in lists of breached passwords. Choose something less common.")
    if login_id and login_id.lower() in pw.lower():
        problems.append("Do not include your user ID in your password.")
    classes = sum(bool(re.search(p, pw)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 3:
        problems.append("Mix at least three of: lower case, upper case, digits, symbols.")
    return problems


def encrypt(value: str) -> str:
    return _fernet.encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet.decrypt(token.encode()).decode()


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def make_jwt(payload: dict, ttl: timedelta = ACCESS_TTL) -> str:
    now = datetime.now(UTC)
    body = {**payload, "iat": int(now.timestamp()), "exp": int((now + ttl).timestamp())}
    return jwt.encode(body, settings.secret_key, algorithm=ALGO)


def decode_jwt(token: str) -> dict:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[ALGO])
    except jwt.ExpiredSignatureError as e:
        raise AppError("SESSION_EXPIRED") from e
    except jwt.PyJWTError as e:
        raise AppError("UNAUTHENTICATED") from e


# ---- TOTP ----------------------------------------------------------------------------------------------------
def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_now(secret: str) -> str:
    return pyotp.TOTP(secret).now()


def verify_totp(secret: str, code: str, last_counter: int | None = None) -> tuple[bool, int | None]:
    """Returns (ok, counter). Rejects replay of an already used time step."""
    code = (code or "").strip().replace(" ", "")
    t = pyotp.TOTP(secret)
    now = datetime.now(UTC)
    for off in (0, -1, 1):
        at = now + timedelta(seconds=30 * off)
        if hmac.compare_digest(t.at(at), code):
            counter = int(at.timestamp() // 30)
            if settings.totp_replay_protection and last_counter is not None and counter <= last_counter:
                return False, None
            return True, counter
    return False, None


def totp_uri(secret: str, login_id: str, issuer: str = "Demo Bank Treasury") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=login_id, issuer_name=issuer)


def deterministic_totp_secret(user_key: str) -> str:
    """Seeded users get stable secrets so the dev token viewer and tests are repeatable."""
    import base64

    raw = hashlib.sha256(f"seed-totp:{user_key}".encode()).digest()[:20]
    return base64.b32encode(raw).decode()


def mask_account(last4: str) -> str:
    return f"••••{last4}"

