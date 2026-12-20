"""Add a personal database relationship visibility preference."""
from alembic import op
import sqlalchemy as sa

revision = "l9a0b1c2d3e4"
down_revision = "k8f9a0b1c2d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("dbml_relationships_visible", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("users", "dbml_relationships_visible")
