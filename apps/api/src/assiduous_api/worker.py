"""Background worker (arq + Redis). Agent work runs here, never in the request cycle.

Start with: ``arq assiduous_api.worker.WorkerSettings``
"""

from typing import Any, ClassVar
from uuid import UUID

import structlog
from anthropic import AsyncAnthropic
from arq.connections import RedisSettings

from agents.ingestion import IngestionConfig
from agents.llm import AnthropicLLM, StructuredLLM
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.logging import configure_logging
from assiduous_api.db.session import get_sessionmaker
from assiduous_api.services.ingestion import run_ingestion
from assiduous_api.services.storage import LocalStorage

log = structlog.get_logger()


class MissingApiKeyLLM:
    """Fails each LLM call with a clear message when no API key is configured."""

    async def parse(self, **_: Any) -> Any:
        msg = "ANTHROPIC_API_KEY is not configured for the worker"
        raise RuntimeError(msg)


def build_llm(settings: Settings) -> StructuredLLM:
    if settings.anthropic_api_key is None:
        return MissingApiKeyLLM()
    client = AsyncAnthropic(api_key=settings.anthropic_api_key.get_secret_value())
    return AnthropicLLM(client)


async def ingest_document(
    ctx: dict[str, Any], document_id: str, *, force_relevant: bool = False
) -> None:
    settings: Settings = ctx["settings"]
    await run_ingestion(
        UUID(document_id),
        sessionmaker=get_sessionmaker(),
        storage=LocalStorage(settings.storage_dir),
        llm=ctx["llm"],
        config=IngestionConfig(
            fast_model=settings.llm_fast_model, strong_model=settings.llm_strong_model
        ),
        force_relevant=force_relevant,
    )


async def ping(ctx: dict[str, Any]) -> str:
    """Smoke-test job to verify the queue works end to end."""
    log.info("worker.ping", job_id=ctx.get("job_id"))
    return "pong"


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.is_deployed)
    ctx["settings"] = settings
    ctx["llm"] = build_llm(settings)
    log.info("worker.startup", llm_configured=settings.anthropic_api_key is not None)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ingest_document, ping]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(str(get_settings().redis_url))
    max_jobs = 4
    job_timeout = 30 * 60  # OCR and extraction of long documents take minutes
    max_tries = 1  # failures are recorded on the document; a person decides to re-run
