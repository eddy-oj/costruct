"""Add a deferred editor source for large DBML roots.

Revision ID: u5f6a7b8c9d0
Revises: t4e5f6a7b8c9
"""

from alembic import op
import sqlalchemy as sa


revision = "u5f6a7b8c9d0"
down_revision = "t4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "canvas_nodes",
        sa.Column("editor_source", sa.Text(), nullable=True),
    )
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        connection.execute(sa.text("""
            UPDATE canvas_nodes
            SET editor_source = COALESCE(
                payload ->> 'dbmlAppliedContent',
                payload ->> 'dbmlContent'
            )
            WHERE node_type = 'dbmlDatabase'
        """))
    else:
        connection.execute(sa.text("""
            UPDATE canvas_nodes
            SET editor_source = COALESCE(
                json_extract(payload, '$.dbmlAppliedContent'),
                json_extract(payload, '$.dbmlContent')
            )
            WHERE node_type = 'dbmlDatabase'
        """))


def downgrade() -> None:
    op.drop_column("canvas_nodes", "editor_source")
