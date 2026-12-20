"""Add fine-grained capabilities to existing MCP tokens.

Revision ID: 1c2d3e4f5a6b
Revises: 0b1c2d3e4f5a
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1c2d3e4f5a6b"
down_revision: Union[str, None] = "0b1c2d3e4f5a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("project_mcp_tokens") as batch_op:
        batch_op.add_column(sa.Column("capabilities", sa.JSON(), nullable=False, server_default="[]"))
    tokens = sa.table(
        "project_mcp_tokens",
        sa.column("access_level", sa.String()),
        sa.column("capabilities", sa.JSON()),
    )
    read = ["boards.read", "documents.read", "objects.read", "project.read", "proposals.read"]
    propose = ["boards.propose", "boards.read", "canvas.propose", "documents.read", "objects.propose", "objects.read", "project.read", "proposals.read"]
    write = ["boards.read", "boards.write", "canvas.write", "documents.read", "objects.read", "objects.write", "project.read", "proposals.read"]
    op.execute(tokens.update().where(tokens.c.access_level == "read").values(capabilities=read))
    op.execute(tokens.update().where(tokens.c.access_level == "propose").values(capabilities=propose))
    op.execute(tokens.update().where(tokens.c.access_level == "write").values(capabilities=write))


def downgrade() -> None:
    with op.batch_alter_table("project_mcp_tokens") as batch_op:
        batch_op.drop_column("capabilities")
