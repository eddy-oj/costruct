"""Index live canvas children for process traversal.

Revision ID: j7e8f9a0b1c2
Revises: h6d7e8f9a0b1
"""
from alembic import op

revision = "j7e8f9a0b1c2"
down_revision = "h6d7e8f9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_canvas_nodes_parent_board_active", "canvas_nodes", ["parent_node_id", "board_id", "deleted_at"])


def downgrade() -> None:
    op.drop_index("ix_canvas_nodes_parent_board_active", table_name="canvas_nodes")
