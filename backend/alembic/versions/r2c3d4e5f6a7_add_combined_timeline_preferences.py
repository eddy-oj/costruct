"""add combined timeline display preferences

Revision ID: r2c3d4e5f6a7
Revises: q1b2c3d4e5f6
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "r2c3d4e5f6a7"
down_revision: Union[str, None] = "q1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("combined_timeline_views", sa.Column("hierarchy_filter", sa.String(length=32), server_default="level:1", nullable=False))
    op.add_column("combined_timeline_views", sa.Column("grid_frequency", sa.String(length=16), server_default="auto", nullable=False))
    op.add_column("combined_timeline_views", sa.Column("range_start", sa.Date(), nullable=True))
    op.add_column("combined_timeline_views", sa.Column("range_end", sa.Date(), nullable=True))
    op.create_table(
        "user_combined_timeline_preferences",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("view_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("hierarchy_filter", sa.String(length=32), nullable=True),
        sa.Column("grid_frequency", sa.String(length=16), nullable=True),
        sa.Column("range_start", sa.Date(), nullable=True),
        sa.Column("range_end", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("grid_frequency IS NULL OR grid_frequency IN ('auto', 'daily', 'weekly', 'fortnightly', 'monthly')", name="user_combined_timeline_preference_grid_frequency"),
        sa.CheckConstraint("(range_start IS NULL AND range_end IS NULL) OR (range_start IS NOT NULL AND range_end IS NOT NULL AND range_end >= range_start)", name="user_combined_timeline_preference_range"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["view_id"], ["combined_timeline_views.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "view_id"),
    )
    op.create_index(op.f("ix_user_combined_timeline_preferences_project_id"), "user_combined_timeline_preferences", ["project_id"])
    op.create_index(op.f("ix_user_combined_timeline_preferences_user_id"), "user_combined_timeline_preferences", ["user_id"])
    op.create_index(op.f("ix_user_combined_timeline_preferences_view_id"), "user_combined_timeline_preferences", ["view_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_user_combined_timeline_preferences_view_id"), table_name="user_combined_timeline_preferences")
    op.drop_index(op.f("ix_user_combined_timeline_preferences_user_id"), table_name="user_combined_timeline_preferences")
    op.drop_index(op.f("ix_user_combined_timeline_preferences_project_id"), table_name="user_combined_timeline_preferences")
    op.drop_table("user_combined_timeline_preferences")
    op.drop_column("combined_timeline_views", "range_end")
    op.drop_column("combined_timeline_views", "range_start")
    op.drop_column("combined_timeline_views", "grid_frequency")
    op.drop_column("combined_timeline_views", "hierarchy_filter")
