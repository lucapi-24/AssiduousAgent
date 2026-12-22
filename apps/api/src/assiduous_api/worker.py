"""Background worker (arq + Redis). Agent work runs here, never in the request cycle.

Start with: ``arq assiduous_api.worker.WorkerSettings``
"""

from typing import Any, ClassVar
from uuid import UUID

import structlog
from arq import func
from arq.connections import RedisSettings

from agents.assumptions import AssumptionsConfig
from agents.forecast import ForecastConfig
from agents.ingestion import IngestionConfig
from agents.llm import StructuredLLM
from agents.providers import build_llm as build_provider_llm
from agents.report import ReportConfig
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.logging import configure_logging
from assiduous_api.db.session import get_sessionmaker
from assiduous_api.services.ingestion import run_ingestion
from assiduous_api.services.planning import STAGE_JOB, run_plan_stage
from assiduous_api.services.storage import LocalStorage

log = structlog.get_logger()


class MissingApiKeyLLM:
    """Fails each LLM call with a clear message when no API key is configured."""

    def __init__(self, variable: str) -> None:
        self._variable = variable

    async def parse(self, **_: Any) -> Any:
        msg = f"{self._variable} is not configured for the worker"
        raise RuntimeError(msg)


def build_llm(settings: Settings) -> StructuredLLM:
    key = settings.llm_api_key
    if key is None:
        return MissingApiKeyLLM(f"{settings.llm_provider.upper()}_API_KEY")
    # Built once per worker process, so the per-minute limit covers every concurrent job.
    return build_provider_llm(
        settings.llm_provider, key.get_secret_value(), requests_per_minute=settings.gemini_rpm
    )


async def ingest_document(
    ctx: dict[str, Any], document_id: str, *, force_relevant: bool = False
) -> None:
    settings: Settings = ctx["settings"]
    await run_ingestion(
        UUID(document_id),
        sessionmaker=get_sessionmaker(),
        storage=LocalStorage(settings.storage_dir),
        llm=ctx["llm"],
        config=IngestionConfig.for_provider(
            settings.llm_provider,
            fast_model=settings.llm_fast_model,
            strong_model=settings.llm_strong_model,
        ),
        force_relevant=force_relevant,
    )


async def run_plan_stage_job(ctx: dict[str, Any], stage_run_id: str) -> None:
    settings: Settings = ctx["settings"]
    await run_plan_stage(
        UUID(stage_run_id),
        sessionmaker=get_sessionmaker(),
        llm=ctx["llm"],
        config=AssumptionsConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
        forecast_config=ForecastConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
        report_config=ReportConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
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
    log.info(
        "worker.startup",
        llm_provider=settings.llm_provider,
        llm_configured=settings.llm_api_key is not None,
    )


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        ingest_document,
        func(run_plan_stage_job, name=STAGE_JOB),
        ping,
    ]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(str(get_settings().redis_url))
    max_jobs = 4
    job_timeout = 30 * 60  # OCR and extraction of long documents take minutes
    # On SIGTERM (a deploy) take no new jobs and let the running ones finish for up to 5 minutes.
    # The container's stop_grace_period must be longer (deploy/compose.yaml).
    job_completion_wait = 5 * 60
    max_tries = 1  # failures are recorded on the document; a person decides to re-run
    health_check_interval = 60  # heartbeat in Redis, read by `arq --check` (container health)
