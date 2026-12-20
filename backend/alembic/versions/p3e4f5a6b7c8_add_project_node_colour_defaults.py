"""add project node colour defaults

Revision ID: p3e4f5a6b7c8
Revises: o2d3e4f5a6b7
"""

from alembic import op
import sqlalchemy as sa

revision = "p3e4f5a6b7c8"
down_revision = "o2d3e4f5a6b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("node_colour_defaults", sa.JSON(), server_default=sa.text("'{}'"), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("node_colour_defaults")
