"""fact verification: positional checks of table cells

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19 13:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_VALUES = ("verified_table", "wrong_column")


def upgrade() -> None:
    # New enum values cannot be used in the transaction that adds them; nothing here uses them.
    for value in NEW_VALUES:
        op.execute(f"ALTER TYPE fact_verification ADD VALUE IF NOT EXISTS '{value}'")


def downgrade() -> None:
    # PostgreSQL cannot drop enum values. Facts with them are mapped to the nearest old status
    # so that the previous code can still read every row; the type keeps the unused values.
    op.execute(
        "UPDATE extracted_facts SET verification = 'verified' WHERE verification = 'verified_table'"
    )
    op.execute(
        "UPDATE extracted_facts SET verification = 'number_not_on_page' "
        "WHERE verification = 'wrong_column'"
    )
