"""Index research reuse and library matching.

Revision ID: 0027_research_reuse
Revises: 0026_research_assistant
"""
from alembic import op
import sqlalchemy as sa

revision = "0027_research_reuse"
down_revision = "0026_research_assistant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    job_columns = {column["name"] for column in inspector.get_columns("research_jobs")}
    for name, column in (
        ("match_key", sa.Column("match_key", sa.String(64), nullable=True)),
        ("scope_key", sa.Column("scope_key", sa.String(500), nullable=True)),
        ("related_job_ids", sa.Column("related_job_ids", sa.Text(), nullable=True)),
    ):
        if name not in job_columns:
            op.add_column("research_jobs", column)
    job_indexes = {index["name"] for index in inspector.get_indexes("research_jobs")}
    if "ix_research_jobs_match_key" not in job_indexes:
        op.create_index("ix_research_jobs_match_key", "research_jobs", ["match_key"])
    entry_columns = {column["name"] for column in inspector.get_columns("reference_entries")}
    if "match_key" not in entry_columns:
        op.add_column("reference_entries", sa.Column("match_key", sa.String(64), nullable=True))
        entry_indexes = {index["name"] for index in inspector.get_indexes("reference_entries")}
        if "ix_reference_entries_match_key" not in entry_indexes:
            op.create_index("ix_reference_entries_match_key", "reference_entries", ["match_key"])
    tables = set(inspector.get_table_names())
    if "research_job_terms" not in tables:
        op.create_table(
            "research_job_terms",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("research_jobs.id"), nullable=False),
            sa.Column("term", sa.String(80), nullable=False),
        )
        op.create_index("ix_research_job_terms_job_id", "research_job_terms", ["job_id"])
        op.create_index("ix_research_job_terms_term", "research_job_terms", ["term"])
    if "research_reuse" not in tables:
        op.create_table(
            "research_reuse",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("subject_type", sa.String(40), nullable=False),
            sa.Column("subject_id", sa.Integer(), nullable=False),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("research_jobs.id"), nullable=False),
            sa.Column("kind", sa.String(40), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_research_reuse_subject_type", "research_reuse", ["subject_type"])
        op.create_index("ix_research_reuse_subject_id", "research_reuse", ["subject_id"])


def downgrade() -> None:
    op.drop_table("research_reuse")
    op.drop_table("research_job_terms")
