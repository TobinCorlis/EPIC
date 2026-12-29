"""Store the answer a source gives for an open question.

Revision ID: 0025_research_quality
Revises: 0024_automated_research
"""
from alembic import op
import sqlalchemy as sa

revision = "0025_research_quality"
down_revision = "0024_automated_research"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_findings")}
    if "answer_given" not in columns:
        op.add_column("research_findings", sa.Column("answer_given", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("research_findings", "answer_given")
