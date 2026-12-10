"""Request and response models of the public API (never the ORM models directly)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agents.ingestion import DocumentType, Verification
from assiduous_api.models import DocumentStatus


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret


class LoginRequest(BaseModel):
    email: str = Field(max_length=320)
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
