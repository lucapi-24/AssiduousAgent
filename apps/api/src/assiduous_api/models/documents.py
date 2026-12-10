"""Uploaded source documents (annual reports, interims, investor presentations...)."""

from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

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
