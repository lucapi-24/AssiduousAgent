"""archive: plans and documents a person has set aside

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17 10:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("plan_runs", "documents"):
        op.add_column(table, sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in ("documents", "plan_runs"):
        op.drop_column(table, "archived_at")
