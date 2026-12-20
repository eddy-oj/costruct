"""add project presence leases and collaboration settings

Revision ID: i4e5f6a7b8c9
Revises: h3d4e5f6a7b8
"""

from alembic import op
import sqlalchemy as sa


revision = "i4e5f6a7b8c9"
down_revision = "h3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("collaboration_settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    with op.batch_alter_table("user_project_preferences") as batch_op:
        batch_op.add_column(sa.Column("collaboration_settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.create_table(
        "project_presence_leases",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["board_id"], ["boards.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("project_id", "user_id", "board_id", "last_seen_at", "last_activity_at"):
        op.create_index(f"ix_project_presence_leases_{column}", "project_presence_leases", [column])


def downgrade() -> None:
    op.drop_table("project_presence_leases")
    with op.batch_alter_table("user_project_preferences") as batch_op:
        batch_op.drop_column("collaboration_settings")
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_column("collaboration_settings")
