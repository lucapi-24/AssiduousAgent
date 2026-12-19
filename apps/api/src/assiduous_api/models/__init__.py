"""Import every model so ``Base.metadata`` is complete (needed by Alembic)."""

from assiduous_api.db.base import Base
from assiduous_api.models.assumptions import Assumption, AssumptionOverride, AssumptionSource
from assiduous_api.models.auth import EmailVerification
from assiduous_api.models.documents import Document, DocumentPage, ExtractedFact
from assiduous_api.models.enums import (
    DocumentStatus,
    RunStatus,
    Scenario,
    StageName,
    UserRole,
    VerificationPurpose,
)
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
    "EmailVerification",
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
    "VerificationPurpose",
]
