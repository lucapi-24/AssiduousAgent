"""Uploaded source documents, their pages and the facts extracted from them."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from agents.ingestion import DocumentType, Verification
from assiduous_api.db.base import Base, Timestamps, UUIDPrimaryKey
from assiduous_api.models._types import pg_enum
from assiduous_api.models.enums import DocumentStatus


class Document(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "documents"
    __table_args__ = (
        # The same file uploaded twice for a company is deduplicated by content hash.
        UniqueConstraint("company_id", "sha256", name="uq_documents_company_sha256"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    uploaded_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    # Opaque key in the storage backend (local disk now, object storage later).
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    status: Mapped[DocumentStatus] = mapped_column(
        pg_enum(DocumentStatus, "document_status"), default=DocumentStatus.UPLOADED
    )
    page_count: Mapped[int | None] = mapped_column(Integer)
    document_type: Mapped[DocumentType | None] = mapped_column(
        pg_enum(DocumentType, "document_type")
    )
    # Full classifier output, ingestion checks and token usage, kept for review and audit.
    classification: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    checks: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    llm_usage: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set aside by a person: kept with its facts, but plans no longer read it.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # agents.ingestion.EXTRACTION_VERSION it was processed with; older ones can be reprocessed.
    extraction_version: Mapped[str | None] = mapped_column(String(20))


class DocumentPage(UUIDPrimaryKey, Base):
    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("document_id", "page_number"),)

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    has_text_layer: Mapped[bool]
    ocr_used: Mapped[bool]
    categories: Mapped[list[str]] = mapped_column(JSONB, default=list)
    parent_company_only: Mapped[bool] = mapped_column(default=False)


class ExtractedFact(UUIDPrimaryKey, Timestamps, Base):
    """A figure or statement read from a document page, with its citation and verification."""

    __tablename__ = "extracted_facts"

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    page_number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    statement: Mapped[str] = mapped_column(String(30))
    canonical_key: Mapped[str] = mapped_column(String(60), index=True)
    label: Mapped[str] = mapped_column(Text)
    period_end: Mapped[date | None] = mapped_column(Date)
    period_months: Mapped[int | None] = mapped_column(Integer)
    printed_value: Mapped[str | None] = mapped_column(String(50))
    value: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))  # in units, scale applied
    unit: Mapped[str] = mapped_column(String(10))
    scale: Mapped[str] = mapped_column(String(10))
    quote: Mapped[str] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    verification: Mapped[Verification] = mapped_column(pg_enum(Verification, "fact_verification"))
