"""Index reusable findings by the point each passage addresses.

Revision ID: 0028_finding_points
Revises: 0027_research_reuse
"""
from alembic import op
import sqlalchemy as sa

revision = "0028_finding_points"
down_revision = "0027_research_reuse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("research_findings")}
    for name, column in (
        ("point", sa.Column("point", sa.Text(), nullable=True)),
        ("point_key", sa.Column("point_key", sa.String(64), nullable=True)),
        ("scope_key", sa.Column("scope_key", sa.String(500), nullable=True)),
    ):
        if name not in columns:
            op.add_column("research_findings", column)
    indexes = {index["name"] for index in inspector.get_indexes("research_findings")}
    if "ix_research_findings_point_key" not in indexes:
        op.create_index("ix_research_findings_point_key", "research_findings", ["point_key"])
    tables = set(inspector.get_table_names())
    if "research_finding_terms" not in tables:
        op.create_table(
            "research_finding_terms",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("finding_id", sa.Integer(), sa.ForeignKey("research_findings.id"), nullable=False),
            sa.Column("term", sa.String(80), nullable=False),
        )
        op.create_index("ix_research_finding_terms_finding_id", "research_finding_terms", ["finding_id"])
        op.create_index("ix_research_finding_terms_term", "research_finding_terms", ["term"])
    if "research_finding_links" not in tables:
        op.create_table(
            "research_finding_links",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("subject_type", sa.String(40), nullable=False),
            sa.Column("subject_id", sa.Integer(), nullable=False),
            sa.Column("finding_id", sa.Integer(), sa.ForeignKey("research_findings.id"), nullable=False),
            sa.Column("kind", sa.String(40), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_research_finding_links_subject_type", "research_finding_links", ["subject_type"])
        op.create_index("ix_research_finding_links_subject_id", "research_finding_links", ["subject_id"])


def downgrade() -> None:
    op.drop_table("research_finding_links")
    op.drop_table("research_finding_terms")
