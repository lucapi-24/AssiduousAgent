"""Request and response models of the public API (never the ORM models directly)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from agents import StageName
from agents.ingestion import EXTRACTION_VERSION, DocumentType, Verification
from assiduous_api.models import DocumentStatus, RunStatus, Scenario
from fin_engine import DriverKey, Line
from fin_engine.forecast import Input


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(min_length=1, max_length=200)


# Deliberately loose (full validation is the code we e-mail); rejects obvious typos.
_EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class SignupCodeRequest(BaseModel):
    email: str = Field(max_length=254, pattern=_EMAIL_PATTERN)


class SignupCodeResponse(BaseModel):
    expires_in_seconds: int
    resend_after_seconds: int


class SignupVerifyRequest(BaseModel):
    email: str = Field(max_length=254, pattern=_EMAIL_PATTERN)
    code: str = Field(pattern=r"^\d{6}$")


class SignupVerifyResponse(BaseModel):
    signup_token: str


class SignupCompleteRequest(BaseModel):
    signup_token: str = Field(min_length=1, max_length=2048)
    full_name: str = Field(min_length=1, max_length=200)
    # The policy (length, repetition, e-mail) is checked by the service with clear messages.
    password: str = Field(min_length=1, max_length=200)


class _FromOrm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CompanyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    fiscal_year_end_month: int = Field(ge=1, le=12)


class CompanyOut(_FromOrm):
    id: UUID
    name: str
    currency: str
    fiscal_year_end_month: int


class DocumentOut(_FromOrm):
    id: UUID
    company_id: UUID
    filename: str
    size_bytes: int
    status: DocumentStatus
    page_count: int | None
    document_type: DocumentType | None
    error: str | None
    created_at: datetime
    processed_at: datetime | None
    archived_at: datetime | None = None
    extraction_version: str | None = None
    # While it waits for a worker: how many jobs, of anybody, go before it.
    jobs_ahead: int | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def extraction_outdated(self) -> bool:
        """Processed with an earlier extraction: reprocessing would apply the current one."""
        done = self.status in {DocumentStatus.PROCESSED, DocumentStatus.DISCARDED}
        return done and self.extraction_version != EXTRACTION_VERSION


class DocumentDetail(DocumentOut):
    classification: dict[str, Any] | None
    checks: list[dict[str, Any]] | None
    llm_usage: list[dict[str, Any]] | None


class FactOut(_FromOrm):
    id: UUID
    document_id: UUID
    page_number: int
    kind: str
    statement: str
    canonical_key: str
    label: str
    period_end: date | None
    period_months: int | None
    printed_value: str | None
    value: Decimal | None
    unit: str
    scale: str
    quote: str
    text: str | None
    verification: Verification


class EventOut(_FromOrm):
    id: int
    type: str
    payload: dict[str, Any]
    created_at: datetime


class ResolvedFact(BaseModel):
    canonical_key: str
    period_end: str | None
    period_months: int | None
    value: Decimal
    source: FactOut
    conflicts: list[FactOut]


# --- Plan runs -------------------------------------------------------------------------------


class PlanRunOut(_FromOrm):
    id: UUID
    company_id: UUID
    status: RunStatus
    current_stage: StageName
    created_at: datetime
    archived_at: datetime | None = None
    # Goes up with every change; send it back as ``seen_version`` when approving or editing.
    version: int
    # While its current stage waits for a worker: how many jobs, of anybody, go before it.
    jobs_ahead: int | None = None


class StageRunOut(_FromOrm):
    id: UUID
    stage: StageName
    attempt: int
    status: RunStatus
    output: dict[str, Any] | None
    checks: list[dict[str, Any]] | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    approved_at: datetime | None


class PlanRunDetail(PlanRunOut):
    stages: list[StageRunOut]


class PlanChange(BaseModel):
    """A change to a plan. It is refused (409) if the plan is not at ``seen_version`` any more:
    somebody else, or the agents, changed it after this person loaded it."""

    seen_version: int | None = Field(default=None, ge=1)


class ApproveRequest(PlanChange):
    # Failing checks block approval unless the reviewer explicitly accepts them.
    accept_failed_checks: bool = False


class HistoricalOverrideIn(PlanChange):
    line: Line
    period_end: date
    value: Decimal = Field(allow_inf_nan=False)
    reason: str = Field(min_length=3, max_length=2000)


_Point = Annotated[str, Field(min_length=1, max_length=400)]


class ReportNarrativeIn(PlanChange):
    """A rewrite of the report's words; sections left out keep their text."""

    model_config = ConfigDict(extra="forbid")

    headline: str | None = Field(default=None, min_length=3, max_length=300)
    summary: list[_Point] | None = Field(default=None, min_length=1, max_length=5)
    funding: list[_Point] | None = Field(default=None, min_length=1, max_length=5)
    risks: list[_Point] | None = Field(default=None, min_length=1, max_length=5)

    def changes(self) -> dict[str, str | list[str]]:
        return {k: v for k, v in self.model_dump(exclude={"seen_version"}).items() if v is not None}


class DriverOverrideIn(PlanChange):
    value: Decimal = Field(allow_inf_nan=False, description="Ratios as fractions: 0.25 is 25%")
    reason: str = Field(min_length=3, max_length=2000)


class ForecastOverrideIn(PlanChange):
    input: Input
    year: str | None = Field(
        default=None,
        pattern=r"^FY\d{4}$",
        description="Forecast year, e.g. FY2028; omit to apply to every year",
    )
    value: Decimal = Field(allow_inf_nan=False, description="Ratios as fractions: 0.25 is 25%")
    reason: str = Field(min_length=3, max_length=2000)


class ScenarioOverrideIn(ForecastOverrideIn):
    scenario: Literal[Scenario.UPSIDE, Scenario.DOWNSIDE] = Field(
        description="The case to change; the base case is changed through the forecast"
    )


class SourceOut(_FromOrm):
    document_id: UUID
    page: int | None
    quote: str


class DriverOverrideOut(_FromOrm):
    previous_value: Decimal
    new_value: Decimal
    reason: str
    user_id: UUID | None
    created_at: datetime


class TargetOut(BaseModel):
    value: Decimal
    year: str  # fiscal year label, e.g. "FY2030"
    rationale: str


class DriverOut(BaseModel):
    driver: DriverKey
    description: str
    value: Decimal
    unit: str
    method: str
    baseline: Decimal | None
    target: TargetOut | None = None
    rationale: str
    sources: list[SourceOut]
    overrides: list[DriverOverrideOut]
