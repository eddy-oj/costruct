"""Persist item folders beneath the virtual BPMN root."""
from alembic import op
import sqlalchemy as sa

revision = "9d4b6f8a0c2e"
down_revision = "p0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("model_object_folders", sa.Column("root_group", sa.String(20), nullable=True))


def downgrade():
    op.drop_column("model_object_folders", "root_group")
