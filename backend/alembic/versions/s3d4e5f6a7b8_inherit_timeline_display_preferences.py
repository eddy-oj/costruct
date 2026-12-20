"""allow ordinary timeline display settings to inherit shared defaults

Revision ID: s3d4e5f6a7b8
Revises: r2c3d4e5f6a7
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "s3d4e5f6a7b8"
down_revision: Union[str, None] = "r2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch_op:
        batch_op.alter_column("hierarchy_filter", existing_type=sa.String(length=32), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE user_timeline_preferences SET hierarchy_filter = 'all' WHERE hierarchy_filter IS NULL")
    with op.batch_alter_table("user_timeline_preferences") as batch_op:
        batch_op.alter_column("hierarchy_filter", existing_type=sa.String(length=32), nullable=False)
