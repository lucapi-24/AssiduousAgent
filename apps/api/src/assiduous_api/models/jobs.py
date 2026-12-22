"""The queue of background work. Postgres holds it; Redis only tells workers to look."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from assiduous_api.db.base import Base, Timestamps, UUIDPrimaryKey
from assiduous_api.models._types import pg_enum
from assiduous_api.models.enums import JobKind, JobStatus

_OPEN = text("status IN ('waiting', 'running')")


class Job(UUIDPrimaryKey, Timestamps, Base):
    """One document to read or one stage to run, on behalf of an organisation.

    It is written in the same transaction as the document or stage run it works on, so there is
    never one without the other. A worker holds a running job through ``claim_token`` and a
    lease it keeps renewing; when the worker dies the lease runs out and the job goes back.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "(document_id IS NOT NULL) <> (stage_run_id IS NOT NULL)", name="one_target"
        ),
        # At most one open job per target, whatever two people click at the same time.
        Index("uq_jobs_open_document", "document_id", unique=True, postgresql_where=_OPEN),
        Index("uq_jobs_open_stage_run", "stage_run_id", unique=True, postgresql_where=_OPEN),
        Index("ix_jobs_open", "status", "organisation_id", postgresql_where=_OPEN),
        Index("ix_jobs_organisation_started", "organisation_id", "started_at"),
    )

    organisation_id: Mapped[UUID] = mapped_column(
        ForeignKey("organisations.id", ondelete="CASCADE")
    )
    kind: Mapped[JobKind] = mapped_column(pg_enum(JobKind, "job_kind"))
    document_id: Mapped[UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    stage_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("stage_runs.id", ondelete="CASCADE")
    )
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[JobStatus] = mapped_column(
        pg_enum(JobStatus, "job_status"), default=JobStatus.WAITING
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    claim_token: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
