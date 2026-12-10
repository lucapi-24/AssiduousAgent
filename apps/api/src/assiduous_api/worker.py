"""Background worker (arq + Redis). Agent stages will run here, never in the request cycle.

Start with: ``arq assiduous_api.worker.WorkerSettings``
"""

from typing import Any, ClassVar

import structlog
from arq.connections import RedisSettings

from assiduous_api.core.config import get_settings
from assiduous_api.core.logging import configure_logging

log = structlog.get_logger()


async def ping(ctx: dict[str, Any]) -> str:
    """Smoke-test job to verify the queue works end to end."""
    log.info("worker.ping", job_id=ctx.get("job_id"))
    return "pong"


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.is_deployed)
    log.info("worker.startup")


class WorkerSettings:
    functions: ClassVar[list[Any]] = [ping]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(str(get_settings().redis_url))
    max_jobs = 10
    job_timeout = 15 * 60  # agent stages can take minutes
