"""add durable user onboarding state

Revision ID: 6f7a8b9c0d1e
Revises: 5e6f7a8b9c0d
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "6f7a8b9c0d1e"
down_revision: Union[str, None] = "5e6f7a8b9c0d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing accounts have already used the product, so do not interrupt
    # them on deploy. ORM-created accounts explicitly start as ``pending``.
    op.add_column(
        "users",
        sa.Column("first_run_welcome_status", sa.String(length=20), nullable=False, server_default="viewed"),
    )
    op.add_column(
        "users",
        sa.Column("canvas_tour_status", sa.String(length=20), nullable=False, server_default="viewed"),
    )


def downgrade() -> None:
    op.drop_column("users", "canvas_tour_status")
    op.drop_column("users", "first_run_welcome_status")
