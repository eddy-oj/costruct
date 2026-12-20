"""add canvas export settings and shared project colour presets

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d3e4f5a6b7c8"
down_revision: Union[str, None] = "c2d3e4f5a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("colour_presets", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("user_project_preferences") as batch:
        batch.add_column(sa.Column("export_settings", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    with op.batch_alter_table("user_project_preferences") as batch:
        batch.drop_column("export_settings")
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("colour_presets")
