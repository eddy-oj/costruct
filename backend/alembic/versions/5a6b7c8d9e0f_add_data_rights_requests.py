"""Add auditable data-rights request lifecycle.

Revision ID: 5a6b7c8d9e0f
Revises: 4f5a6b7c8d9e
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "5a6b7c8d9e0f"
down_revision: Union[str, None] = "4f5a6b7c8d9e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_rights_requests",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("requester_email", sa.String(length=320), nullable=False),
        sa.Column("request_type", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("assigned_to_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "request_type IN ('access', 'export', 'correction', 'restriction', 'deletion')",
            name=op.f("ck_data_rights_requests_data_rights_request_type"),
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'in_review', 'waiting_on_requester', 'fulfilled', 'rejected', 'cancelled')",
            name=op.f("ck_data_rights_requests_data_rights_request_status"),
        ),
        sa.ForeignKeyConstraint(["assigned_to_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("user_id", "requester_email", "request_type", "status", "assigned_to_id", "due_at"):
        op.create_index(op.f(f"ix_data_rights_requests_{column}"), "data_rights_requests", [column])


def downgrade() -> None:
    op.drop_table("data_rights_requests")
