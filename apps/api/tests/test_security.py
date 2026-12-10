from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from assiduous_api.core.config import Settings
from assiduous_api.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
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
