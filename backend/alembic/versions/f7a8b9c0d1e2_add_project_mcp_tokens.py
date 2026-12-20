"""add project MCP tokens

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-08-15 23:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7a8b9c0d1e2"
down_revision: Union[str, None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_mcp_tokens",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("access_level", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("access_level IN ('read', 'write')", name=op.f("ck_project_mcp_tokens_mcp_token_access_level")),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], name=op.f("fk_project_mcp_tokens_created_by_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], name=op.f("fk_project_mcp_tokens_project_id_projects"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_mcp_tokens")),
    )
    op.create_index(op.f("ix_project_mcp_tokens_created_by_id"), "project_mcp_tokens", ["created_by_id"], unique=False)
    op.create_index(op.f("ix_project_mcp_tokens_expires_at"), "project_mcp_tokens", ["expires_at"], unique=False)
    op.create_index(op.f("ix_project_mcp_tokens_project_id"), "project_mcp_tokens", ["project_id"], unique=False)
    op.create_index(op.f("ix_project_mcp_tokens_token_hash"), "project_mcp_tokens", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_project_mcp_tokens_token_hash"), table_name="project_mcp_tokens")
    op.drop_index(op.f("ix_project_mcp_tokens_project_id"), table_name="project_mcp_tokens")
    op.drop_index(op.f("ix_project_mcp_tokens_expires_at"), table_name="project_mcp_tokens")
    op.drop_index(op.f("ix_project_mcp_tokens_created_by_id"), table_name="project_mcp_tokens")
    op.drop_table("project_mcp_tokens")
