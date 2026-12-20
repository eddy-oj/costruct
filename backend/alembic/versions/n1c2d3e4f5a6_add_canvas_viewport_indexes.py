"""add canvas viewport indexes

Revision ID: n1c2d3e4f5a6
Revises: m0b1c2d3e4f5
"""

from alembic import op

revision = "n1c2d3e4f5a6"
down_revision = "m0b1c2d3e4f5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_canvas_nodes_board_x", "canvas_nodes", ["board_id", "x"])
    op.create_index("ix_canvas_nodes_board_y", "canvas_nodes", ["board_id", "y"])
    op.create_index("ix_canvas_edges_board_source", "canvas_edges", ["board_id", "source_node_id"])
    op.create_index("ix_canvas_edges_board_target", "canvas_edges", ["board_id", "target_node_id"])


def downgrade() -> None:
    op.drop_index("ix_canvas_edges_board_target", table_name="canvas_edges")
    op.drop_index("ix_canvas_edges_board_source", table_name="canvas_edges")
    op.drop_index("ix_canvas_nodes_board_y", table_name="canvas_nodes")
    op.drop_index("ix_canvas_nodes_board_x", table_name="canvas_nodes")
