"""Add privacy-minimised authentication rate limits.

Revision ID: 6b7c8d9e0f1a
Revises: 5a6b7c8d9e0f
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "6b7c8d9e0f1a"
down_revision: Union[str, None] = "5a6b7c8d9e0f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "auth_rate_limit_buckets",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("scope_hash", sa.String(length=64), nullable=False),
        sa.Column("operation_class", sa.String(length=48), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "request_count >= 0",
            name=op.f("ck_auth_rate_limit_buckets_auth_rate_request_count"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_hash", "operation_class"),
    )
    for column in ("scope_hash", "operation_class", "window_started_at"):
        op.create_index(
            op.f(f"ix_auth_rate_limit_buckets_{column}"),
            "auth_rate_limit_buckets",
            [column],
        )


def downgrade() -> None:
    op.drop_table("auth_rate_limit_buckets")
