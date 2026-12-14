"""Import every model so ``Base.metadata`` is complete (needed by Alembic)."""

from assiduous_api.db.base import Base
from assiduous_api.models.assumptions import Assumption, AssumptionOverride, AssumptionSource
from assiduous_api.models.documents import Document, DocumentPage, ExtractedFact
from assiduous_api.models.enums import DocumentStatus, RunStatus, Scenario, StageName, UserRole
from assiduous_api.models.runs import (
    AgentEvent,
    ForecastOverride,
    HistoricalOverride,
    PlanRun,
    StageRun,
)
from assiduous_api.models.tenancy import Company, Organisation, User

__all__ = [
    "AgentEvent",
    "Assumption",
    "AssumptionOverride",
    "AssumptionSource",
    "Base",
    "Company",
    "Document",
    "DocumentPage",
    "DocumentStatus",
    "ExtractedFact",
    "ForecastOverride",
    "HistoricalOverride",
    "Organisation",
    "PlanRun",
    "RunStatus",
    "Scenario",
    "StageName",
    "StageRun",
    "User",
    "UserRole",
]
