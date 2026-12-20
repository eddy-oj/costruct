"""add timeline user-filter and sort preferences

Revision ID: j5f6a7b8c9d0
Revises: i4e5f6a7b8c9
"""

import sqlalchemy as sa
from alembic import op


revision = "j5f6a7b8c9d0"
down_revision = "i4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.add_column(sa.Column("user_filter_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
        batch.add_column(sa.Column("sort_mode", sa.String(length=16), nullable=False, server_default="outline"))
        batch.create_check_constraint(
            "user_timeline_preference_sort_mode",
            "sort_mode IN ('outline', 'start_asc', 'start_desc')",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.drop_constraint("user_timeline_preference_sort_mode", type_="check")
        batch.drop_column("sort_mode")
        batch.drop_column("user_filter_ids")
