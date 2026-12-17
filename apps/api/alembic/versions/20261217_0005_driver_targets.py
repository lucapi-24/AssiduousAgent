"""driver targets: a cited management target the base case climbs to

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("assumptions", sa.Column("target_value", sa.Numeric(20, 6), nullable=True))
    op.add_column("assumptions", sa.Column("target_year", sa.Integer(), nullable=True))
    op.add_column("assumptions", sa.Column("target_rationale", sa.Text(), nullable=True))
    op.add_column(
        "assumptions",
        sa.Column("target_sources", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("assumptions", "target_sources")
    op.drop_column("assumptions", "target_rationale")
    op.drop_column("assumptions", "target_year")
    op.drop_column("assumptions", "target_value")
