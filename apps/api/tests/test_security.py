from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from assiduous_api.core.config import Settings
from assiduous_api.core.security import (
    InvalidTokenError,
    SignupClaims,
    WeakPasswordError,
    check_password_policy,
    create_access_token,
    create_signup_token,
    decode_access_token,
    decode_signup_token,
    generate_code,
    hash_code,
    hash_password,
    verify_code,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2")
    assert verify_password("correct horse battery staple", hashed)
    assert not verify_password("wrong", hashed)


def test_token_roundtrip(settings: Settings) -> None:
    user_id = uuid4()
    assert decode_access_token(create_access_token(user_id, settings), settings) == user_id


def test_expired_token_rejected(settings: Settings) -> None:
    old = datetime.now(UTC) - timedelta(days=1)
    token = create_access_token(uuid4(), settings, now=old)
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)


def test_token_signed_with_other_secret_rejected(settings: Settings) -> None:
    other = Settings(environment="test", jwt_secret="y" * 64)  # type: ignore[arg-type]
    with pytest.raises(InvalidTokenError):
        decode_access_token(create_access_token(uuid4(), other), settings)


def test_production_rejects_default_secret() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment="production")


def test_production_signup_needs_smtp() -> None:
    secret = "s" * 64
    with pytest.raises(ValueError, match="EMAIL_BACKEND=smtp"):
        Settings(environment="production", jwt_secret=secret)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="SMTP_SECURITY=none"):
        Settings(
            environment="production",
            jwt_secret=secret,  # type: ignore[arg-type]
            email_backend="smtp",
            smtp_host="smtp.example.com",
            smtp_security="none",
        )
    Settings(environment="production", jwt_secret=secret, signup_enabled=False)  # type: ignore[arg-type]
    Settings(
        environment="production",
        jwt_secret=secret,  # type: ignore[arg-type]
        email_backend="smtp",
        smtp_host="smtp.example.com",
    )


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("short", "at least 12"),
        ("x" * 129, "at most 128"),
        ("abababababababab", "repetitive"),
        ("my-janedoe-password", "e-mail"),
    ],
)
def test_password_policy_rejects(password: str, message: str) -> None:
    with pytest.raises(WeakPasswordError, match=message):
        check_password_policy(password, email="janedoe@example.com")


def test_password_policy_accepts_passphrase() -> None:
    check_password_policy("correct horse battery staple", email="janedoe@example.com")


def test_codes_are_six_digits_and_vary() -> None:
    codes = {generate_code() for _ in range(200)}
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert len(codes) > 150


def test_code_hash_is_keyed_and_bound_to_its_row(settings: Settings) -> None:
    hashed = hash_code("123456", salt="row-1", settings=settings)
    assert verify_code("123456", hashed, salt="row-1", settings=settings)
    assert not verify_code("123457", hashed, salt="row-1", settings=settings)
    assert not verify_code("123456", hashed, salt="row-2", settings=settings)
    other = Settings(environment="test", jwt_secret="y" * 64)  # type: ignore[arg-type]
    assert not verify_code("123456", hashed, salt="row-1", settings=other)
    assert not verify_code("123456", "-", salt="row-1", settings=settings)


def test_signup_token_roundtrip_and_type_separation(settings: Settings) -> None:
    claims = SignupClaims(verification_id=uuid4(), email="a@example.com")
    token = create_signup_token(claims, settings)
    assert decode_signup_token(token, settings) == claims
    # Neither token can stand in for the other.
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings)
    with pytest.raises(InvalidTokenError):
        decode_signup_token(create_access_token(uuid4(), settings), settings)


def test_signup_token_expires(settings: Settings) -> None:
    claims = SignupClaims(verification_id=uuid4(), email="a@example.com")
    old = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(InvalidTokenError):
        decode_signup_token(create_signup_token(claims, settings, now=old), settings)
