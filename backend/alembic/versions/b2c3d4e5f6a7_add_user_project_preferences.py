"""add per-user project pane preferences

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-08-17 23:50:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_project_preferences",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("pane_state", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_user_project_preferences_project_id_projects"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_user_project_preferences_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_project_preferences")),
        sa.UniqueConstraint("user_id", "project_id", name=op.f("uq_user_project_preferences_user_id")),
    )
    op.create_index(op.f("ix_user_project_preferences_project_id"), "user_project_preferences", ["project_id"], unique=False)
    op.create_index(op.f("ix_user_project_preferences_user_id"), "user_project_preferences", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_user_project_preferences_user_id"), table_name="user_project_preferences")
    op.drop_index(op.f("ix_user_project_preferences_project_id"), table_name="user_project_preferences")
    op.drop_table("user_project_preferences")
