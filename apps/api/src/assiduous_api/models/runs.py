"""A plan run walks the pipeline; each stage execution is a StageRun awaiting human approval."""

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
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from assiduous_api.db.base import Base, Timestamps, UUIDPrimaryKey
from assiduous_api.models._types import pg_enum
from assiduous_api.models.enums import RunStatus, Scenario, StageName


class PlanRun(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "plan_runs"

    company_id: Mapped[UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), index=True
    )
    created_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[RunStatus] = mapped_column(
        pg_enum(RunStatus, "run_status"), default=RunStatus.PENDING
    )
    current_stage: Mapped[StageName] = mapped_column(
        pg_enum(StageName, "stage_name"), default=StageName.INGESTION
    )
    # Goes up with every change a person or the worker makes. Whoever approves or edits says
    # which version they were looking at, so nobody acts on a plan that has moved on.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Hidden from the company's plans; kept whole (approvals, overrides) and can be restored.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StageRun(UUIDPrimaryKey, Timestamps, Base):
    """One execution of one stage. Re-running a stage creates a new attempt (full history)."""

    __tablename__ = "stage_runs"
    __table_args__ = (UniqueConstraint("plan_run_id", "stage", "attempt"),)

    plan_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("plan_runs.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[StageName] = mapped_column(pg_enum(StageName, "stage_name"))
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[RunStatus] = mapped_column(
        pg_enum(RunStatus, "run_status"), default=RunStatus.PENDING
    )
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Results of automatic validation (balance sheet balances, cash reconciles, citations...).
    checks: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HistoricalOverride(UUIDPrimaryKey, Timestamps, Base):
    """A person's value for one line of one historical year. Append-only: the latest wins."""

    __tablename__ = "historical_overrides"
    __table_args__ = (
        Index("ix_historical_overrides_run_line", "plan_run_id", "line", "period_end"),
    )

    plan_run_id: Mapped[UUID] = mapped_column(ForeignKey("plan_runs.id", ondelete="CASCADE"))
    line: Mapped[str] = mapped_column(String(50))  # fin_engine.Line
    period_end: Mapped[date] = mapped_column(Date)
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6))
    reason: Mapped[str] = mapped_column(Text)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ForecastOverride(UUIDPrimaryKey, Timestamps, Base):
    """A person's value for one forecast input, for one year or (``year_label`` null) all years.

    Append-only: the latest row for an input and year wins. ``scenario`` lets the scenarios
    stage keep its own adjustments next to the base case.
    """

    __tablename__ = "forecast_overrides"
    __table_args__ = (Index("ix_forecast_overrides_run_scenario", "plan_run_id", "scenario"),)

    plan_run_id: Mapped[UUID] = mapped_column(ForeignKey("plan_runs.id", ondelete="CASCADE"))
    scenario: Mapped[Scenario] = mapped_column(pg_enum(Scenario, "scenario"))
    input: Mapped[str] = mapped_column(String(50))  # fin_engine.forecast.Input
    year_label: Mapped[str | None] = mapped_column(String(20))  # "FY2028"; null = every year
    value: Mapped[Decimal] = mapped_column(Numeric(24, 6))
    reason: Mapped[str] = mapped_column(Text)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class AgentEvent(Base):
    """Append-only log of what an agent did; streamed live to the UI and kept for audit.

    An event belongs to a pipeline stage run or, for document ingestion, to a document.
    """

    __tablename__ = "agent_events"
    __table_args__ = (
        Index("ix_agent_events_stage_run_id_id", "stage_run_id", "id"),
        Index("ix_agent_events_document_id_id", "document_id", "id"),
        CheckConstraint(
            "(stage_run_id IS NOT NULL) <> (document_id IS NOT NULL)", name="one_owner"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    stage_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("stage_runs.id", ondelete="CASCADE")
    )
    document_id: Mapped[UUID | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(50))  # e.g. "tool_call", "message", "check"
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
