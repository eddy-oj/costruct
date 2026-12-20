"""add user canvas view mode

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "e4f5a6b7c8d9"
down_revision: Union[str, None] = "d3e4f5a6b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("canvas_view_mode", sa.String(length=2), nullable=False, server_default="3d"))
        batch.create_check_constraint("valid_canvas_view_mode", "canvas_view_mode IN ('2d', '3d')")


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("valid_canvas_view_mode", type_="check")
        batch.drop_column("canvas_view_mode")
