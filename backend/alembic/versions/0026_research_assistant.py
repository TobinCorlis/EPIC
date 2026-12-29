"""Add the research-assistant waiting state.

Revision ID: 0026_research_assistant
Revises: 0025_research_quality
"""
from alembic import op
import sqlalchemy as sa

revision = "0026_research_assistant"
down_revision = "0025_research_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("ALTER TYPE researchjobstatus ADD VALUE IF NOT EXISTS 'waiting'"))
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_jobs")}
    if "assistant_waiting_at" not in columns:
        op.add_column("research_jobs", sa.Column("assistant_waiting_at", sa.DateTime(), nullable=True))
    if "assistant_claimed_by" not in columns:
        op.add_column("research_jobs", sa.Column("assistant_claimed_by", sa.String(120), nullable=True))
    if "research_rejections" not in inspector.get_table_names():
        op.create_table(
            "research_rejections",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("research_jobs.id"), nullable=False, index=True),
            sa.Column("url", sa.String(2048), nullable=True),
            sa.Column("title", sa.String(500), nullable=True),
            sa.Column("quote", sa.Text(), nullable=True),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("research_rejections")
    op.drop_column("research_jobs", "assistant_claimed_by")
    op.drop_column("research_jobs", "assistant_waiting_at")
