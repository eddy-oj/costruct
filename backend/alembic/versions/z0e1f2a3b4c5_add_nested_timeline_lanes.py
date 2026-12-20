"""add nested timeline lanes

Revision ID: z0e1f2a3b4c5
Revises: y9d0e1f2a3b4
"""
from alembic import op
import sqlalchemy as sa

revision = "z0e1f2a3b4c5"
down_revision = "y9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("timeline_lanes") as batch:
        batch.add_column(sa.Column("parent_id", sa.Uuid(native_uuid=False), nullable=True))
        batch.add_column(sa.Column("sibling_order", sa.Integer(), nullable=False, server_default="0"))
        batch.create_foreign_key("fk_timeline_lanes_parent_id_timeline_lanes", "timeline_lanes", ["parent_id"], ["id"], ondelete="RESTRICT")
        batch.create_index("ix_timeline_lanes_parent_id", ["parent_id"])
    op.execute(sa.text("UPDATE timeline_lanes SET sibling_order = sort_order"))
    op.create_index("ix_timeline_lanes_tree_order", "timeline_lanes", ["timeline_id", "parent_id", "sibling_order", "id"])
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.add_column(sa.Column("lane_hierarchy_filter", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("user_timeline_preferences") as batch:
        batch.drop_column("lane_hierarchy_filter")
    op.drop_index("ix_timeline_lanes_tree_order", table_name="timeline_lanes")
    with op.batch_alter_table("timeline_lanes") as batch:
        batch.drop_index("ix_timeline_lanes_parent_id")
        batch.drop_constraint("fk_timeline_lanes_parent_id_timeline_lanes", type_="foreignkey")
        batch.drop_column("sibling_order")
        batch.drop_column("parent_id")
