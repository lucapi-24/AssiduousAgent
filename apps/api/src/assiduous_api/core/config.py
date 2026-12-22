"""Typed settings loaded from environment variables (12-factor)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agents.providers import GEMINI_DEFAULT_RPM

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

    # Connections per process: keep processes x (size + overflow) under Postgres's
    # max_connections (100 by default).
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    db_pool_timeout_seconds: float = Field(default=10, gt=0, le=60)

    # Work each worker process does at once. Documents (OCR) are what uses memory, so they
    # have a limit of their own; run more worker processes to do more in parallel.
    worker_max_jobs: int = Field(default=4, ge=1, le=50)
    worker_max_documents: int = Field(default=2, ge=1, le=50)
    # On shutdown, time given to running jobs to end before they go back to the queue.
    worker_drain_seconds: float = Field(default=5, ge=0, le=3600)
    # Documents and stages one organisation may have waiting.
    max_waiting_jobs_per_organisation: int = Field(default=20, ge=1, le=1000)
    # Uploads, page previews and exports each API process handles at once; others wait briefly.
    api_heavy_concurrency: int = Field(default=2, ge=1, le=50)
    api_heavy_wait_seconds: float = Field(default=20, gt=0, le=60)

    # Requests, counted in Redis across every API process.
    rate_limit_per_user_per_minute: int = Field(default=300, ge=1)
    login_attempts_per_account_per_15_minutes: int = Field(default=10, ge=1)
    login_attempts_per_ip_per_15_minutes: int = Field(default=100, ge=1)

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
    # Requests per minute per Gemini model across every worker (counted in Redis).
    gemini_rpm: int = Field(default=GEMINI_DEFAULT_RPM, ge=1)
    anthropic_api_key: SecretStr | None = None
    # Optional overrides of the provider's default models.
    llm_fast_model: str | None = None
    llm_strong_model: str | None = None

    # Self-service sign-up: e-mail -> one-time code -> password.
    signup_enabled: bool = True
    signup_code_ttl_minutes: int = Field(default=15, ge=5, le=60)
    signup_code_max_attempts: int = Field(default=5, ge=1, le=10)
    signup_resend_cooldown_seconds: int = Field(default=60, ge=0, le=3600)
    signup_max_codes_per_email_per_hour: int = Field(default=5, ge=1, le=50)
    signup_max_codes_per_ip_per_hour: int = Field(default=20, ge=1, le=1000)
    # Time allowed between entering the code and choosing the password.
    signup_token_ttl_minutes: int = Field(default=15, ge=5, le=60)

    # Outgoing e-mail. "console" only logs the message (local development and tests);
    # "smtp" works with any provider, e.g. Brevo's free plan or Gmail with an app password.
    email_backend: Literal["console", "smtp"] = "console"
    email_from: str = "Assiduous <no-reply@localhost>"
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    # "starttls" (port 587), "ssl" (implicit TLS, port 465) or "none" (local catchers only).
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=10, gt=0, le=60)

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
        if self.is_deployed and self.signup_enabled:
            if self.email_backend != "smtp" or not self.smtp_host:
                msg = "Sign-up needs EMAIL_BACKEND=smtp and SMTP_HOST when deployed"
                raise ValueError(msg)
            if self.smtp_security == "none":
                msg = "SMTP_SECURITY=none is only allowed for local development"
                raise ValueError(msg)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
