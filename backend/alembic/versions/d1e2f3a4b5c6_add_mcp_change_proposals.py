"""Add governed MCP change proposals.

Revision ID: d1e2f3a4b5c6
Revises: c0d1e2f3a4b5
Create Date: 2026-08-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, None] = "c0d1e2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("project_mcp_tokens") as batch_op:
        batch_op.drop_constraint(op.f("ck_project_mcp_tokens_mcp_token_access_level"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_project_mcp_tokens_mcp_token_access_level"),
            "access_level IN ('read', 'propose', 'write')",
        )
    op.create_table(
        "project_change_proposals",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("mcp_token_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("operation", sa.String(length=48), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decision_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'applying', 'applied', 'rejected', 'failed')",
            name=op.f("ck_project_change_proposals_project_change_proposal_status"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["mcp_token_id"], ["project_mcp_tokens.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decision_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mcp_token_id", "idempotency_key"),
    )
    for column in ("project_id", "created_by_id", "mcp_token_id", "operation", "status", "decision_by_id"):
        op.create_index(op.f(f"ix_project_change_proposals_{column}"), "project_change_proposals", [column])


def downgrade() -> None:
    op.drop_table("project_change_proposals")
    with op.batch_alter_table("project_mcp_tokens") as batch_op:
        batch_op.drop_constraint(op.f("ck_project_mcp_tokens_mcp_token_access_level"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_project_mcp_tokens_mcp_token_access_level"),
            "access_level IN ('read', 'write')",
        )
