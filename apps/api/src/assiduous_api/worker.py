"""Background worker. Agent work runs here, never in the request cycle.

The queue is the ``jobs`` table, read by the dispatcher; arq hosts the process (signals,
heartbeat) and delivers the wake-up call that makes new work start at once.

Start with: ``arq assiduous_api.worker.WorkerSettings``
"""

from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

import structlog
from arq import func
from arq.connections import RedisSettings
from redis.asyncio import Redis

from agents.assumptions import AssumptionsConfig
from agents.forecast import ForecastConfig
from agents.ingestion import IngestionConfig
from agents.llm import StructuredLLM
from agents.providers import build_llm as build_provider_llm
from agents.report import ReportConfig
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.logging import configure_logging
from assiduous_api.db.session import get_sessionmaker
from assiduous_api.models import JobKind
from assiduous_api.services.dispatcher import Dispatcher
from assiduous_api.services.ingestion import run_ingestion
from assiduous_api.services.jobs import WAKE_JOB, Claim
from assiduous_api.services.llm_limit import SharedRateLimiter
from assiduous_api.services.planning import run_plan_stage
from assiduous_api.services.storage import LocalStorage

log = structlog.get_logger()


class MissingApiKeyLLM:
    """Fails each LLM call with a clear message when no API key is configured."""

    def __init__(self, variable: str) -> None:
        self._variable = variable

    async def parse(self, **_: Any) -> Any:
        msg = f"{self._variable} is not configured for the worker"
        raise RuntimeError(msg)


def build_llm(settings: Settings, redis: Redis | None = None) -> StructuredLLM:
    key = settings.llm_api_key
    if key is None:
        return MissingApiKeyLLM(f"{settings.llm_provider.upper()}_API_KEY")
    rpm = settings.gemini_rpm
    return build_provider_llm(
        settings.llm_provider,
        key.get_secret_value(),
        requests_per_minute=rpm,
        # Google counts requests per API key, whichever worker sends them, so they share a count.
        limiter=None if redis is None else lambda model: SharedRateLimiter(redis, model, rpm),
    )


async def ingest_document(settings: Settings, llm: StructuredLLM, claim: Claim) -> None:
    await run_ingestion(
        claim.target_id,
        sessionmaker=get_sessionmaker(),
        storage=LocalStorage(settings.storage_dir),
        llm=llm,
        config=IngestionConfig.for_provider(
            settings.llm_provider,
            fast_model=settings.llm_fast_model,
            strong_model=settings.llm_strong_model,
        ),
        force_relevant=bool(claim.options.get("force_relevant")),
        finish=claim.finish,
    )


async def run_stage(settings: Settings, llm: StructuredLLM, claim: Claim) -> None:
    await run_plan_stage(
        claim.target_id,
        sessionmaker=get_sessionmaker(),
        llm=llm,
        config=AssumptionsConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
        forecast_config=ForecastConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
        report_config=ReportConfig.for_provider(
            settings.llm_provider, model=settings.llm_strong_model
        ),
        finish=claim.finish,
    )


def build_dispatcher(settings: Settings, llm: StructuredLLM) -> Dispatcher:
    def bind(
        handler: Callable[[Settings, StructuredLLM, Claim], Awaitable[None]],
    ) -> Callable[[Claim], Awaitable[None]]:
        return lambda claim: handler(settings, llm, claim)

    return Dispatcher(
        get_sessionmaker(),
        {JobKind.DOCUMENT: bind(ingest_document), JobKind.STAGE: bind(run_stage)},
        max_jobs=settings.worker_max_jobs,
        max_documents=settings.worker_max_documents,
    )


async def wake(ctx: dict[str, Any]) -> None:
    """Something was queued: look now instead of at the next poll."""
    dispatcher: Dispatcher = ctx["dispatcher"]
    dispatcher.wake()


async def ping(ctx: dict[str, Any]) -> str:
    """Smoke-test job to verify the queue works end to end."""
    log.info("worker.ping", job_id=ctx.get("job_id"))
    return "pong"


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.is_deployed)
    ctx["settings"] = settings
    ctx["dispatcher"] = build_dispatcher(settings, build_llm(settings, ctx["redis"]))
    ctx["dispatcher"].start()
    log.info(
        "worker.startup",
        llm_provider=settings.llm_provider,
        llm_configured=settings.llm_api_key is not None,
        max_jobs=settings.worker_max_jobs,
        max_documents=settings.worker_max_documents,
    )


async def shutdown(ctx: dict[str, Any]) -> None:
    settings: Settings = ctx["settings"]
    await ctx["dispatcher"].stop(drain_s=settings.worker_drain_seconds)


class WorkerSettings:
    functions: ClassVar[list[Any]] = [
        func(wake, name=WAKE_JOB, keep_result=0),
        ping,
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(str(get_settings().redis_url))
    max_tries = 1
    health_check_interval = 60  # heartbeat in Redis, read by `arq --check` (container health)
