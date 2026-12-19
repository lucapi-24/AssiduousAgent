"""signup: one-time e-mail codes (hashed) for self-service registration

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-19 11:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

purpose = sa.Enum("signup", name="verification_purpose")


def upgrade() -> None:
    op.create_table(
        "email_verifications",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("purpose", purpose, nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.SmallInteger(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requester_ip", sa.String(length=45), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "attempts >= 0", name=op.f("ck_email_verifications_attempts_non_negative")
        ),
        sa.CheckConstraint(
            "email = lower(email)", name=op.f("ck_email_verifications_email_lowercase")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_verifications")),
    )
    op.create_index(
        "ix_email_verifications_email_created", "email_verifications", ["email", "created_at"]
    )
    op.create_index(
        "ix_email_verifications_ip_created", "email_verifications", ["requester_ip", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_email_verifications_ip_created", table_name="email_verifications")
    op.drop_index("ix_email_verifications_email_created", table_name="email_verifications")
    op.drop_table("email_verifications")
    purpose.drop(op.get_bind(), checkfirst=False)
