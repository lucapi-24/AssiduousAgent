"""FastAPI application factory."""

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from assiduous_api import __version__
from assiduous_api.api.middleware import RequestContextMiddleware
from assiduous_api.api.router import api_router
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.is_deployed)

    app = FastAPI(
        title="Assiduous Financial Plan API",
        version=__version__,
        # Interactive docs only outside production.
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
    )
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
