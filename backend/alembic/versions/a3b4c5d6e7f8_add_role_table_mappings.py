"""Add lightweight database role-table mappings.

Revision ID: a3b4c5d6e7f8
Revises: 9d4b6f8a0c2e, z0e1f2a3b4c5, c2d3e4f5a6b7
"""

from alembic import op
import sqlalchemy as sa


revision = "a3b4c5d6e7f8"
down_revision = ("9d4b6f8a0c2e", "z0e1f2a3b4c5", "c2d3e4f5a6b7")
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("database_instances") as batch:
        batch.add_column(
            sa.Column(
                "role_table_mappings",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[]'"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("database_instances") as batch:
        batch.drop_column("role_table_mappings")
