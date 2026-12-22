"""jobs: the queue of background work, shared fairly; plan runs get a version

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-22 11:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

kind = sa.Enum("document", "stage", name="job_kind")
status = sa.Enum("waiting", "running", "done", "failed", "cancelled", name="job_status")
OPEN = sa.text("status IN ('waiting', 'running')")


def upgrade() -> None:
    op.add_column(
        "plan_runs", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.create_table(
        "jobs",
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("kind", kind, nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("stage_run_id", sa.Uuid(), nullable=True),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", status, nullable=False),
        sa.Column("attempts", sa.SmallInteger(), nullable=False),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(document_id IS NOT NULL) <> (stage_run_id IS NOT NULL)",
            name=op.f("ck_jobs_one_target"),
        ),
        sa.ForeignKeyConstraint(
            ["organisation_id"],
            ["organisations.id"],
            name=op.f("fk_jobs_organisation_id_organisations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_jobs_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["stage_run_id"],
            ["stage_runs.id"],
            name=op.f("fk_jobs_stage_run_id_stage_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index(
        "uq_jobs_open_document", "jobs", ["document_id"], unique=True, postgresql_where=OPEN
    )
    op.create_index(
        "uq_jobs_open_stage_run", "jobs", ["stage_run_id"], unique=True, postgresql_where=OPEN
    )
    op.create_index("ix_jobs_open", "jobs", ["status", "organisation_id"], postgresql_where=OPEN)
    op.create_index("ix_jobs_organisation_started", "jobs", ["organisation_id", "started_at"])

    # Work that was waiting or half done in the old queue (or stuck since a worker died) is
    # queued again, so nothing is lost on the upgrade.
    op.execute("UPDATE documents SET status = 'uploaded' WHERE status = 'processing'")
    op.execute("UPDATE stage_runs SET status = 'pending' WHERE status = 'running'")
    op.execute("""
        INSERT INTO jobs (id, organisation_id, kind, document_id, options, status, attempts,
                          created_at)
        SELECT gen_random_uuid(), c.organisation_id, 'document', d.id, '{}', 'waiting', 0,
               d.created_at
        FROM documents d JOIN companies c ON c.id = d.company_id
        WHERE d.status = 'uploaded'
    """)
    op.execute("""
        INSERT INTO jobs (id, organisation_id, kind, stage_run_id, options, status, attempts,
                          created_at)
        SELECT gen_random_uuid(), c.organisation_id, 'stage', s.id, '{}', 'waiting', 0,
               s.created_at
        FROM stage_runs s
        JOIN plan_runs p ON p.id = s.plan_run_id
        JOIN companies c ON c.id = p.company_id
        WHERE s.status = 'pending'
    """)


def downgrade() -> None:
    op.drop_table("jobs")
    status.drop(op.get_bind(), checkfirst=False)
    kind.drop(op.get_bind(), checkfirst=False)
    op.drop_column("plan_runs", "version")
