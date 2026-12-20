"""add first-class board folders

Revision ID: h2c3d4e5f6a7
Revises: g1b2c3d4e5f6
"""

from alembic import op
import sqlalchemy as sa


revision = "h2c3d4e5f6a7"
down_revision = "g1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "board_folders",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("parent_folder_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["parent_folder_id"], ["board_folders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "name"),
    )
    op.create_index("ix_board_folders_project_id", "board_folders", ["project_id"])
    op.create_index("ix_board_folders_parent_folder_id", "board_folders", ["parent_folder_id"])
    with op.batch_alter_table("boards") as batch_op:
        batch_op.add_column(sa.Column("folder_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            "fk_boards_folder_id_board_folders", "board_folders", ["folder_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_boards_folder_id", ["folder_id"])


def downgrade() -> None:
    with op.batch_alter_table("boards") as batch_op:
        batch_op.drop_index("ix_boards_folder_id")
        batch_op.drop_constraint("fk_boards_folder_id_board_folders", type_="foreignkey")
        batch_op.drop_column("folder_id")
    op.drop_index("ix_board_folders_parent_folder_id", table_name="board_folders")
    op.drop_index("ix_board_folders_project_id", table_name="board_folders")
    op.drop_table("board_folders")
