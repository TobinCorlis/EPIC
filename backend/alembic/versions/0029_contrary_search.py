"""Record whether a research job searched for contrary evidence.

Revision ID: 0029_contrary_search
Revises: 0028_finding_points
"""
from alembic import op
import sqlalchemy as sa

revision = "0029_contrary_search"
down_revision = "0028_finding_points"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_jobs")}
    if "contrary_searched" not in columns:
        op.add_column("research_jobs", sa.Column("contrary_searched", sa.Boolean(), nullable=False, server_default=sa.false()))
    if "contrary_found" not in columns:
        op.add_column("research_jobs", sa.Column("contrary_found", sa.Boolean(), nullable=True))
    if "contrary_note" not in columns:
        op.add_column("research_jobs", sa.Column("contrary_note", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_jobs")}
    if "contrary_note" in columns:
        op.drop_column("research_jobs", "contrary_note")
    if "contrary_found" in columns:
        op.drop_column("research_jobs", "contrary_found")
    if "contrary_searched" in columns:
        op.drop_column("research_jobs", "contrary_searched")
