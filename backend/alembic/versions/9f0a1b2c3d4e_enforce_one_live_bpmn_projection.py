"""Enforce one live BPMN process projection per canonical model object.

Revision ID: 9f0a1b2c3d4e
Revises: 8e9f0a1b2c3d
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f0a1b2c3d4e"
down_revision = "8e9f0a1b2c3d"
branch_labels = None
depends_on = None


_LIVE_BPMN_PROJECTION = sa.text(
    "deleted_at IS NULL AND node_type = 'bpmnContainer' "
    "AND model_object_id IS NOT NULL"
)


def upgrade() -> None:
    # Do not repair or discard ambiguous legacy projections here. Existing
    # duplicates make the unique-index build fail so an operator must resolve
    # them explicitly before canonical authoring is enabled.
    op.create_index(
        "uq_canvas_nodes_live_bpmn_container_model_object",
        "canvas_nodes",
        ["model_object_id"],
        unique=True,
        sqlite_where=_LIVE_BPMN_PROJECTION,
        postgresql_where=_LIVE_BPMN_PROJECTION,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_canvas_nodes_live_bpmn_container_model_object",
        table_name="canvas_nodes",
    )
