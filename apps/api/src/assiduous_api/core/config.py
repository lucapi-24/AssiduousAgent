"""Typed settings loaded from environment variables (12-factor)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULT = "insecure-dev-secret-change-me"
_MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    database_url: PostgresDsn = PostgresDsn(
        "postgresql+psycopg://assiduous:change-me@localhost:5432/assiduous"
    )
    redis_url: RedisDsn = RedisDsn("redis://localhost:6379/0")

    jwt_secret: SecretStr = SecretStr(_INSECURE_DEFAULT)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_ttl_minutes: int = Field(default=30, ge=1, le=24 * 60)

    cors_origins: list[str] = ["http://localhost:3000"]

    storage_dir: Path = Path("./storage")
    max_upload_mb: int = Field(default=25, ge=1, le=200)
    max_upload_pages: int = Field(default=500, ge=1, le=2000)

    # LLM provider: "gemini" (free tier of Google AI Studio) or "anthropic".
    llm_provider: Literal["gemini", "anthropic"] = "gemini"
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    # Optional overrides of the provider's default models.
    llm_fast_model: str | None = None
    llm_strong_model: str | None = None

    @property
    def llm_api_key(self) -> SecretStr | None:
        return self.gemini_api_key if self.llm_provider == "gemini" else self.anthropic_api_key

    @property
    def is_deployed(self) -> bool:
        return self.environment in {"staging", "production"}

    @model_validator(mode="after")
    def _reject_insecure_secrets_when_deployed(self) -> "Settings":
        secret = self.jwt_secret.get_secret_value()
        if self.is_deployed and (secret == _INSECURE_DEFAULT or len(secret) < _MIN_SECRET_LENGTH):
            msg = "JWT_SECRET must be set to a random value of at least 32 characters"
            raise ValueError(msg)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
