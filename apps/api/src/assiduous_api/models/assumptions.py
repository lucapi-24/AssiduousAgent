"""Model drivers derived by the agents, their sources and every human override."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from assiduous_api.db.base import Base, Timestamps, UUIDPrimaryKey
from assiduous_api.models._types import pg_enum
from assiduous_api.models.enums import Scenario

MONEY = Numeric(20, 6)


class Assumption(UUIDPrimaryKey, Timestamps, Base):
    """Current value of a driver for one attempt of the assumptions stage.

    The stage output keeps what the agents proposed; this table holds what the forecast uses,
    including people's overrides. Each attempt has its own rows, so history is kept.
    """

    __tablename__ = "assumptions"
    __table_args__ = (UniqueConstraint("stage_run_id", "scenario", "driver", "period_label"),)

    plan_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("plan_runs.id", ondelete="CASCADE"), index=True
    )
    stage_run_id: Mapped[UUID] = mapped_column(
        ForeignKey("stage_runs.id", ondelete="CASCADE"), index=True
    )
    scenario: Mapped[Scenario] = mapped_column(pg_enum(Scenario, "scenario"))
    # Driver key, e.g. "revenue.customer_count", "opex.headcount", "wc.debtor_days".
    driver: Mapped[str] = mapped_column(String(100))
    period_label: Mapped[str] = mapped_column(String(20))  # "FY26", "FY27-M03"...
    value: Mapped[Decimal] = mapped_column(MONEY)
    unit: Mapped[str] = mapped_column(String(30))  # fin_engine.Unit: ratio, days, amount, count
    rationale: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(20))  # fin_engine.Method
    baseline: Mapped[Decimal | None] = mapped_column(MONEY)  # historical value, if changed
    # A cited management target the base case climbs to by the fiscal year ``target_year``.
    target_value: Mapped[Decimal | None] = mapped_column(MONEY)
    target_year: Mapped[int | None] = mapped_column(Integer)
    target_rationale: Mapped[str | None] = mapped_column(Text)
    target_sources: Mapped[list[str] | None] = mapped_column(JSONB)  # ingestion fact ids


class AssumptionSource(UUIDPrimaryKey, Base):
    """Citation backing an assumption. Validation requires at least one per assumption."""

    __tablename__ = "assumption_sources"

    assumption_id: Mapped[UUID] = mapped_column(
        ForeignKey("assumptions.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"), index=True
    )
    page: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)


class AssumptionOverride(UUIDPrimaryKey, Timestamps, Base):
    """Audit trail of human changes. The assumption keeps the current value."""

    __tablename__ = "assumption_overrides"

    assumption_id: Mapped[UUID] = mapped_column(
        ForeignKey("assumptions.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    previous_value: Mapped[Decimal] = mapped_column(MONEY)
    new_value: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(Text)
