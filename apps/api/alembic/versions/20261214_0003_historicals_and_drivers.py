"""historicals and drivers: overrides of historical lines, drivers per stage attempt

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14 13:31:11.351404
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Not detected by autogenerate. Postgres cannot drop an enum value, so downgrade keeps it.
    op.execute("ALTER TYPE run_status ADD VALUE IF NOT EXISTS 'stale'")
    op.create_table(
        "historical_overrides",
        sa.Column("plan_run_id", sa.Uuid(), nullable=False),
        sa.Column("line", sa.String(length=50), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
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
            name=op.f("fk_historical_overrides_plan_run_id_plan_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_historical_overrides_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_historical_overrides")),
    )
    op.create_index(
        "ix_historical_overrides_run_line",
        "historical_overrides",
        ["plan_run_id", "line", "period_end"],
        unique=False,
    )
    op.add_column("assumptions", sa.Column("stage_run_id", sa.Uuid(), nullable=False))
    op.add_column("assumptions", sa.Column("method", sa.String(length=20), nullable=False))
    op.add_column(
        "assumptions", sa.Column("baseline", sa.Numeric(precision=20, scale=6), nullable=True)
    )
    op.drop_constraint(op.f("uq_assumptions_plan_run_id"), "assumptions", type_="unique")
    op.create_index(
        op.f("ix_assumptions_stage_run_id"), "assumptions", ["stage_run_id"], unique=False
    )
    op.create_unique_constraint(
        op.f("uq_assumptions_stage_run_id"),
        "assumptions",
        ["stage_run_id", "scenario", "driver", "period_label"],
    )
    op.create_foreign_key(
        op.f("fk_assumptions_stage_run_id_stage_runs"),
        "assumptions",
        "stage_runs",
        ["stage_run_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_assumptions_stage_run_id_stage_runs"), "assumptions", type_="foreignkey"
    )
    op.drop_constraint(op.f("uq_assumptions_stage_run_id"), "assumptions", type_="unique")
    op.drop_index(op.f("ix_assumptions_stage_run_id"), table_name="assumptions")
    op.create_unique_constraint(
        op.f("uq_assumptions_plan_run_id"),
        "assumptions",
        ["plan_run_id", "scenario", "driver", "period_label"],
        postgresql_nulls_not_distinct=False,
    )
    op.drop_column("assumptions", "baseline")
    op.drop_column("assumptions", "method")
    op.drop_column("assumptions", "stage_run_id")
    op.drop_index("ix_historical_overrides_run_line", table_name="historical_overrides")
    op.drop_table("historical_overrides")
