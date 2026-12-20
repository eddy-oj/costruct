"""add personal timeline grid and visible-range preferences

Revision ID: f6b7c8d9e0a1
Revises: f5a6b7c8d9e0
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f6b7c8d9e0a1"
down_revision: Union[str, None] = "f5a6b7c8d9e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.add_column(sa.Column("grid_frequency", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("visible_range_start", sa.Date(), nullable=True))
        batch.add_column(sa.Column("visible_range_end", sa.Date(), nullable=True))
        batch.create_check_constraint(
            "user_timeline_preference_grid_frequency",
            "grid_frequency IS NULL OR grid_frequency IN ('auto', 'daily', 'weekly', 'fortnightly', 'monthly')",
        )
        batch.create_check_constraint(
            "user_timeline_preference_visible_range",
            "(visible_range_start IS NULL AND visible_range_end IS NULL) OR "
            "(visible_range_start IS NOT NULL AND visible_range_end IS NOT NULL AND visible_range_end >= visible_range_start)",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.drop_constraint("user_timeline_preference_visible_range", type_="check")
        batch.drop_constraint("user_timeline_preference_grid_frequency", type_="check")
        batch.drop_column("visible_range_end")
        batch.drop_column("visible_range_start")
        batch.drop_column("grid_frequency")
