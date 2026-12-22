"""FastAPI application factory."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import uvicorn
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from assiduous_api import __version__
from assiduous_api.api.middleware import RequestContextMiddleware
from assiduous_api.api.router import api_router
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.logging import configure_logging
from assiduous_api.services.jobs import QueueFullError
from assiduous_api.services.limits import (
    BusyError,
    Gate,
    NoLimiter,
    RedisRequestLimiter,
    RequestLimiter,
    TooManyRequestsError,
)
from assiduous_api.services.ports import JobQueue

_RETRY_SOON_S = 5
# Argon2 uses 64 MiB and a CPU core per check, by design.
PASSWORD_CHECKS = 2


def _refuse(status_code: int, detail: str, retry_after: int) -> JSONResponse:
    headers: Mapping[str, str] = {"Retry-After": str(retry_after)}
    return JSONResponse({"detail": detail}, status_code, headers=headers)


def _add_overload_handlers(app: FastAPI) -> None:
    """Too much at once is answered with "come back in N seconds", never with a 500."""

    @app.exception_handler(TooManyRequestsError)
    async def too_many(_: Request, exc: TooManyRequestsError) -> JSONResponse:
        return _refuse(status.HTTP_429_TOO_MANY_REQUESTS, str(exc), exc.retry_after_seconds)

    @app.exception_handler(QueueFullError)
    async def queue_full(_: Request, exc: QueueFullError) -> JSONResponse:
        return _refuse(status.HTTP_429_TOO_MANY_REQUESTS, str(exc), 60)

    @app.exception_handler(BusyError)
    async def busy(_: Request, exc: BusyError) -> JSONResponse:
        return _refuse(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc), _RETRY_SOON_S)

    @app.exception_handler(PoolTimeoutError)
    async def no_connection(_: Request, exc: PoolTimeoutError) -> JSONResponse:
        detail = "The server is busy. Try again in a few seconds"
        return _refuse(status.HTTP_503_SERVICE_UNAVAILABLE, detail, _RETRY_SOON_S)


def create_app(
    settings: Settings | None = None,
    queue: JobQueue | None = None,
    limiter: RequestLimiter | None = None,
) -> FastAPI:
    """Build the app. Pass ``queue`` in tests to avoid connecting to Redis."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.is_deployed)
    redis_url = str(settings.redis_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if queue is not None:
            yield
            return
        pool = await create_pool(RedisSettings.from_dsn(redis_url))
        app.state.queue = pool
        app.state.limiter = RedisRequestLimiter(pool)
        try:
            yield
        finally:
            await pool.aclose()

    app = FastAPI(
        lifespan=lifespan,
        title="Assiduous Financial Plan API",
        version=__version__,
        # Interactive docs only outside production.
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
    )
    app.state.queue = queue
    app.state.limiter = limiter or NoLimiter()  # replaced by Redis's at start-up
    app.state.heavy = Gate(settings.api_heavy_concurrency, wait_s=settings.api_heavy_wait_seconds)
    app.state.passwords = Gate(PASSWORD_CHECKS, wait_s=settings.api_heavy_wait_seconds)
    _add_overload_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router)
    return app


def run() -> None:  # pragma: no cover - entry point
    uvicorn.run("assiduous_api.main:create_app", factory=True, host="0.0.0.0", port=8000)  # noqa: S104
