"""documents: extraction version they were processed with

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-21 11:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing documents stay NULL: processed before versions were recorded, so outdated.
    op.add_column("documents", sa.Column("extraction_version", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "extraction_version")
