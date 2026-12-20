"""Add database-enforced source links for BPMN canvas elements.

Revision ID: n9d0e1f2a3b4
Revises: m8c9d0e1f2a3

This is intentionally schema-only. Legacy payload source markers are not
scanned or backfilled.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "n9d0e1f2a3b4"
down_revision = "m8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("canvas_nodes") as batch_op:
        batch_op.add_column(sa.Column("source_model_object_id", sa.Uuid(native_uuid=False), nullable=True))
        batch_op.create_foreign_key(
            "fk_canvas_nodes_source_model_object_id_model_objects",
            "model_objects",
            ["source_model_object_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_canvas_nodes_source_model_object_id", ["source_model_object_id"])


def downgrade() -> None:
    with op.batch_alter_table("canvas_nodes") as batch_op:
        batch_op.drop_index("ix_canvas_nodes_source_model_object_id")
        batch_op.drop_constraint("fk_canvas_nodes_source_model_object_id_model_objects", type_="foreignkey")
        batch_op.drop_column("source_model_object_id")
