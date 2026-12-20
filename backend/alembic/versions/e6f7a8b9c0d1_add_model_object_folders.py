"""add user-created model object folders

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-08-15 22:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e6f7a8b9c0d1"
down_revision: Union[str, None] = "d5e6f7a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "model_object_folders",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_model_object_folders_project_id_projects"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_object_folders")),
        sa.UniqueConstraint("project_id", "name", name=op.f("uq_model_object_folders_project_id")),
    )
    op.create_index(op.f("ix_model_object_folders_project_id"), "model_object_folders", ["project_id"], unique=False)
    with op.batch_alter_table("model_objects") as batch_op:
        batch_op.add_column(sa.Column("folder_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            "fk_model_objects_folder_id_model_object_folders",
            "model_object_folders", ["folder_id"], ["id"], ondelete="SET NULL",
        )
        batch_op.create_index("ix_model_objects_folder_id", ["folder_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("model_objects") as batch_op:
        batch_op.drop_index("ix_model_objects_folder_id")
        batch_op.drop_constraint("fk_model_objects_folder_id_model_object_folders", type_="foreignkey")
        batch_op.drop_column("folder_id")
    op.drop_index(op.f("ix_model_object_folders_project_id"), table_name="model_object_folders")
    op.drop_table("model_object_folders")
