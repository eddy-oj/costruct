"""Minimise canvas model identity.

Revision ID: b9c0d1e2f3a4
Revises: c8d9e0f1a2b3
Create Date: 2026-08-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b9c0d1e2f3a4"
down_revision: Union[str, None] = "c8d9e0f1a2b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Visual-only rows no longer need catalogue identities. Semantic/reusable
    # rows retain their existing links.
    connection = op.get_bind()
    model_objects = sa.table(
        "model_objects",
        sa.column("id", sa.Uuid(native_uuid=False)),
        sa.column("object_type", sa.String()),
    )
    visual_types = (
        "line", "arrow", "rect", "circle", "text", "code", "container",
        "image", "icon", "combinedTimelineView",
    )
    visual_ids = sa.select(model_objects.c.id).where(model_objects.c.object_type.in_(visual_types))

    for table_name in ("canvas_nodes", "canvas_edges"):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(
                f"fk_{table_name}_model_object_id_model_objects",
                type_="foreignkey",
            )
            batch_op.alter_column(
                "model_object_id",
                existing_type=sa.Uuid(native_uuid=False),
                nullable=True,
            )
            batch_op.create_foreign_key(
                f"fk_{table_name}_model_object_id_model_objects",
                "model_objects",
                ["model_object_id"],
                ["id"],
                ondelete="SET NULL",
            )
        table = sa.table(
            table_name,
            sa.column("model_object_id", sa.Uuid(native_uuid=False)),
        )
        connection.execute(
            table.update()
            .where(table.c.model_object_id.in_(visual_ids))
            .values(model_object_id=None)
        )

    connection.execute(model_objects.delete().where(model_objects.c.object_type.in_(visual_types)))
    with op.batch_alter_table("model_objects") as batch_op:
        batch_op.drop_index("ix_model_objects_board_id")
        batch_op.drop_constraint("fk_model_objects_board_id_boards", type_="foreignkey")
        batch_op.drop_column("board_id")


def downgrade() -> None:
    with op.batch_alter_table("model_objects") as batch_op:
        batch_op.add_column(sa.Column("board_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            "fk_model_objects_board_id_boards",
            "boards",
            ["board_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_model_objects_board_id", ["board_id"])

    # A downgrade cannot recover deleted visual-only catalogue rows. It only
    # restores the previous structural constraints for remaining references.
    for table_name in ("canvas_nodes", "canvas_edges"):
        table = sa.table(
            table_name,
            sa.column("id", sa.Uuid(native_uuid=False)),
            sa.column("model_object_id", sa.Uuid(native_uuid=False)),
        )
        if op.get_bind().execute(
            sa.select(sa.func.count()).select_from(table).where(table.c.model_object_id.is_(None))
        ).scalar_one():
            raise RuntimeError(
                f"Cannot downgrade while {table_name} contains board-local rows without model objects"
            )
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(
                f"fk_{table_name}_model_object_id_model_objects",
                type_="foreignkey",
            )
            batch_op.alter_column(
                "model_object_id",
                existing_type=sa.Uuid(native_uuid=False),
                nullable=False,
            )
            batch_op.create_foreign_key(
                f"fk_{table_name}_model_object_id_model_objects",
                "model_objects",
                ["model_object_id"],
                ["id"],
                ondelete="CASCADE",
            )
