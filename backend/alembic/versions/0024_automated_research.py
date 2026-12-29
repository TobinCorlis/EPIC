"""Map automated evidence searches to the topic, claim, or answer they were run for.

Revision ID: 0024_automated_research
Revises: 0023_retraction_direction
"""
from alembic import op
import sqlalchemy as sa

from app.models.research import ResearchFinding, ResearchSearch

revision = "0024_automated_research"
down_revision = "0023_retraction_direction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_jobs")}
    additions = [
        ("subject_type", sa.Column("subject_type", sa.String(40), nullable=True)),
        ("subject_id", sa.Column("subject_id", sa.Integer(), nullable=True)),
        ("debate_id", sa.Column("debate_id", sa.Integer(), nullable=True)),
        ("claim_id", sa.Column("claim_id", sa.Integer(), nullable=True)),
        ("argument_node_id", sa.Column("argument_node_id", sa.Integer(), nullable=True)),
        ("library_entry_id", sa.Column("library_entry_id", sa.Integer(), nullable=True)),
        ("outcome", sa.Column("outcome", sa.String(40), nullable=True)),
        ("searched_catalogs", sa.Column("searched_catalogs", sa.Text(), nullable=True)),
    ]
    for name, column in additions:
        if name not in columns:
            op.add_column("research_jobs", column)
    ResearchSearch.__table__.create(bind=bind, checkfirst=True)
    ResearchFinding.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    ResearchFinding.__table__.drop(bind=bind, checkfirst=True)
    ResearchSearch.__table__.drop(bind=bind, checkfirst=True)
    for name in (
        "searched_catalogs",
        "outcome",
        "library_entry_id",
        "argument_node_id",
        "claim_id",
        "debate_id",
        "subject_id",
        "subject_type",
    ):
        op.drop_column("research_jobs", name)
