"""Versioned API router. New feature routers are registered here."""

from fastapi import APIRouter

from assiduous_api.api.routes import health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
