"""forecast overrides: people's values for forecast inputs, per year or for all years

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14 15:14:15.292047
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forecast_overrides",
        sa.Column("plan_run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "scenario",
            # The type exists since 0001 (assumptions.scenario).
            postgresql.ENUM("base", "upside", "downside", name="scenario", create_type=False),
            nullable=False,
        ),
        sa.Column("input", sa.String(length=50), nullable=False),
        sa.Column("year_label", sa.String(length=20), nullable=True),
        sa.Column("value", sa.Numeric(precision=24, scale=6), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["plan_run_id"],
            ["plan_runs.id"],
            name=op.f("fk_forecast_overrides_plan_run_id_plan_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_forecast_overrides_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_overrides")),
    )
    op.create_index(
        "ix_forecast_overrides_run_scenario",
        "forecast_overrides",
        ["plan_run_id", "scenario"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_forecast_overrides_run_scenario", table_name="forecast_overrides")
    op.drop_table("forecast_overrides")
