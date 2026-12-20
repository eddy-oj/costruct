"""Add shared MCP rate and concurrency state.

Revision ID: 2d3e4f5a6b7c
Revises: 1c2d3e4f5a6b
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "2d3e4f5a6b7c"
down_revision: Union[str, None] = "1c2d3e4f5a6b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mcp_rate_limit_buckets",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("token_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("operation_class", sa.String(length=24), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("request_count >= 0", name=op.f("ck_mcp_rate_limit_buckets_mcp_rate_request_count")),
        sa.ForeignKeyConstraint(["token_id"], ["project_mcp_tokens.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_id", "operation_class"),
    )
    for column in ("token_id", "operation_class", "window_started_at"):
        op.create_index(op.f(f"ix_mcp_rate_limit_buckets_{column}"), "mcp_rate_limit_buckets", [column])
    op.create_table(
        "mcp_request_leases",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("token_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["token_id"], ["project_mcp_tokens.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("token_id", "expires_at", "created_at"):
        op.create_index(op.f(f"ix_mcp_request_leases_{column}"), "mcp_request_leases", [column])


def downgrade() -> None:
    op.drop_table("mcp_request_leases")
    op.drop_table("mcp_rate_limit_buckets")
