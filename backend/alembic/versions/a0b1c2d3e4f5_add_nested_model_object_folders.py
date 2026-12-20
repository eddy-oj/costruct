"""Add nested Explorer model-object folders.

Revision ID: a0b1c2d3e4f5
Revises: 9f0a1b2c3d4e
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a0b1c2d3e4f5"
down_revision = "9f0a1b2c3d4e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_object_folders") as batch_op:
        batch_op.add_column(sa.Column("parent_folder_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            "fk_model_object_folders_parent_folder_id_model_object_folders",
            "model_object_folders",
            ["parent_folder_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_model_object_folders_parent_folder_id", ["parent_folder_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("model_object_folders") as batch_op:
        batch_op.drop_index("ix_model_object_folders_parent_folder_id")
        batch_op.drop_constraint(
            "fk_model_object_folders_parent_folder_id_model_object_folders",
            type_="foreignkey",
        )
        batch_op.drop_column("parent_folder_id")
