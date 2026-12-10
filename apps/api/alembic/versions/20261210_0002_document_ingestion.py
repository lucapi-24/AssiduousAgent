"""document ingestion

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10 12:11:38.844012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Not detected by autogenerate. Postgres cannot drop an enum value, so downgrade keeps it.
    op.execute("ALTER TYPE document_status ADD VALUE IF NOT EXISTS 'discarded'")
    op.create_table(
        "document_pages",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("has_text_layer", sa.Boolean(), nullable=False),
        sa.Column("ocr_used", sa.Boolean(), nullable=False),
        sa.Column("categories", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("parent_company_only", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_document_pages_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_pages")),
        sa.UniqueConstraint(
            "document_id", "page_number", name=op.f("uq_document_pages_document_id")
        ),
    )
    op.create_index(
        op.f("ix_document_pages_document_id"), "document_pages", ["document_id"], unique=False
    )
    op.create_table(
        "extracted_facts",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("statement", sa.String(length=30), nullable=False),
        sa.Column("canonical_key", sa.String(length=60), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("period_months", sa.Integer(), nullable=True),
        sa.Column("printed_value", sa.String(length=50), nullable=True),
        sa.Column("value", sa.Numeric(precision=24, scale=6), nullable=True),
        sa.Column("unit", sa.String(length=10), nullable=False),
        sa.Column("scale", sa.String(length=10), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column(
            "verification",
            sa.Enum(
                "verified",
                "verified_ocr",
                "needs_review_scan",
                "number_not_on_page",
                "quote_not_on_page",
                "invalid_value",
                "unknown_page",
                name="fact_verification",
            ),
            nullable=False,
        ),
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
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_extracted_facts_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extracted_facts")),
    )
    op.create_index(
        op.f("ix_extracted_facts_canonical_key"), "extracted_facts", ["canonical_key"], unique=False
    )
    op.create_index(
        op.f("ix_extracted_facts_document_id"), "extracted_facts", ["document_id"], unique=False
    )
    op.add_column("agent_events", sa.Column("document_id", sa.Uuid(), nullable=True))
    op.alter_column("agent_events", "stage_run_id", existing_type=sa.UUID(), nullable=True)
    op.create_index(
        "ix_agent_events_document_id_id", "agent_events", ["document_id", "id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_agent_events_document_id_documents"),
        "agent_events",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column("documents", sa.Column("page_count", sa.Integer(), nullable=True))
    document_type = postgresql.ENUM(
        "annual_report",
        "preliminary_results",
        "interim_results",
        "admission_document",
        "trading_update",
        "agm_statement",
        "capital_markets",
        "investor_presentation",
        "other",
        name="document_type",
    )
    document_type.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "documents",
        sa.Column(
            "document_type", postgresql.ENUM(name="document_type", create_type=False), nullable=True
        ),
    )
    op.add_column(
        "documents",
        sa.Column("classification", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "documents", sa.Column("checks", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column(
        "documents", sa.Column("llm_usage", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("documents", sa.Column("error", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "one_owner", "agent_events", "(stage_run_id IS NOT NULL) <> (document_id IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_agent_events_one_owner"), "agent_events", type_="check")
    op.drop_column("documents", "processed_at")
    op.drop_column("documents", "error")
    op.drop_column("documents", "llm_usage")
    op.drop_column("documents", "checks")
    op.drop_column("documents", "classification")
    op.drop_column("documents", "document_type")
    op.drop_column("documents", "page_count")
    op.drop_constraint(
        op.f("fk_agent_events_document_id_documents"), "agent_events", type_="foreignkey"
    )
    op.drop_index("ix_agent_events_document_id_id", table_name="agent_events")
    op.alter_column("agent_events", "stage_run_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("agent_events", "document_id")
    op.drop_index(op.f("ix_extracted_facts_document_id"), table_name="extracted_facts")
    op.drop_index(op.f("ix_extracted_facts_canonical_key"), table_name="extracted_facts")
    op.drop_table("extracted_facts")
    op.drop_index(op.f("ix_document_pages_document_id"), table_name="document_pages")
    op.drop_table("document_pages")
    for enum_name in ("document_type", "fact_verification"):
        sa.Enum(name=enum_name).drop(op.get_bind(), checkfirst=True)
