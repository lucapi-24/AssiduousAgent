"""Versioned API router. New feature routers are registered here."""

from fastapi import APIRouter

from assiduous_api.api.routes import auth, companies, documents, health, plans

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(companies.router)
api_router.include_router(documents.router)
api_router.include_router(plans.router)
