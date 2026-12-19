"""Password hashing (Argon2), JWTs and one-time e-mail codes."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from assiduous_api.core.config import Settings

_password_hash = PasswordHash.recommended()

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
CODE_DIGITS = 6

TokenType = Literal["access", "signup"]


class InvalidTokenError(Exception):
    """Raised when a token is missing, malformed, expired, forged or of the wrong type."""


class WeakPasswordError(ValueError):
    """Raised when a new password does not meet the password policy."""


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return _password_hash.verify(password, hashed)


def check_password_policy(password: str, *, email: str | None = None) -> None:
    """Length-based policy (NIST SP 800-63B): long passphrases beat composition rules."""
    if len(password) < MIN_PASSWORD_LENGTH:
        msg = f"The password must have at least {MIN_PASSWORD_LENGTH} characters"
        raise WeakPasswordError(msg)
    if len(password) > MAX_PASSWORD_LENGTH:
        msg = f"The password must have at most {MAX_PASSWORD_LENGTH} characters"
        raise WeakPasswordError(msg)
    if len(set(password)) < 4:  # noqa: PLR2004 - e.g. "aaaaaaaaaaaa"
        msg = "The password is too repetitive"
        raise WeakPasswordError(msg)
    if email:
        local_part = email.split("@", 1)[0].lower()
        if len(local_part) >= 4 and local_part in password.lower():  # noqa: PLR2004
            msg = "The password must not contain your e-mail address"
            raise WeakPasswordError(msg)


# --- One-time codes ---------------------------------------------------------------------------


def generate_code() -> str:
    """A uniformly random numeric code, e.g. ``"042917"``."""
    return f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"


def _code_key(settings: Settings) -> bytes:
    # A key of its own, derived from the server secret, so codes are never hashed with the
    # same key that signs tokens.
    secret = settings.jwt_secret.get_secret_value().encode()
    return hashlib.sha256(b"assiduous/email-code/v1:" + secret).digest()


def hash_code(code: str, *, salt: str, settings: Settings) -> str:
    """Keyed hash of a code. A plain hash of a 6-digit code could be reversed by trying all
    million values; with HMAC that needs the server secret too. ``salt`` binds it to one row."""
    message = f"{salt}:{code}".encode()
    return hmac.new(_code_key(settings), message, hashlib.sha256).hexdigest()


def verify_code(code: str, hashed: str, *, salt: str, settings: Settings) -> bool:
    return hmac.compare_digest(hash_code(code, salt=salt, settings=settings), hashed)


# --- JWTs -------------------------------------------------------------------------------------


def _encode(
    payload: dict[str, Any], ttl: timedelta, settings: Settings, now: datetime | None
) -> str:
    issued_at = now or datetime.now(UTC)
    claims = {**payload, "iat": issued_at, "exp": issued_at + ttl}
    return jwt.encode(
        claims, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm
    )


def _decode(token: str, expected_type: TokenType, settings: Settings) -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError(str(exc)) from exc
    if payload.get("type") != expected_type:
        msg = f"Not a {expected_type} token"
        raise InvalidTokenError(msg)
    return payload


def create_access_token(subject: UUID, settings: Settings, *, now: datetime | None = None) -> str:
    ttl = timedelta(minutes=settings.jwt_access_token_ttl_minutes)
    return _encode({"sub": str(subject), "type": "access"}, ttl, settings, now)


def decode_access_token(token: str, settings: Settings) -> UUID:
    try:
        return UUID(_decode(token, "access", settings)["sub"])
    except ValueError as exc:
        raise InvalidTokenError(str(exc)) from exc


@dataclass(frozen=True)
class SignupClaims:
    verification_id: UUID
    email: str


def create_signup_token(
    claims: SignupClaims, settings: Settings, *, now: datetime | None = None
) -> str:
    """Proof that ``email`` was verified; exchanged once for an account (single use is
    enforced in the database through the verification row)."""
    ttl = timedelta(minutes=settings.signup_token_ttl_minutes)
    payload = {"sub": str(claims.verification_id), "email": claims.email, "type": "signup"}
    return _encode(payload, ttl, settings, now)


def decode_signup_token(token: str, settings: Settings) -> SignupClaims:
    payload = _decode(token, "signup", settings)
    email = payload.get("email")
    if not isinstance(email, str):
        msg = "Signup token without e-mail"
        raise InvalidTokenError(msg)
    try:
        return SignupClaims(verification_id=UUID(payload["sub"]), email=email)
    except ValueError as exc:
        raise InvalidTokenError(str(exc)) from exc
