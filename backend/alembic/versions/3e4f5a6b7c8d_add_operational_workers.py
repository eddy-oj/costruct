"""Add operational worker heartbeat state.

Revision ID: 3e4f5a6b7c8d
Revises: 2d3e4f5a6b7c
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "3e4f5a6b7c8d"
down_revision: Union[str, None] = "2d3e4f5a6b7c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "operational_workers",
        sa.Column("worker_id", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("active_jobs", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("version", sa.String(length=80), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "active_jobs >= 0 AND active_jobs <= capacity",
            name=op.f("ck_operational_workers_operational_worker_active_jobs"),
        ),
        sa.CheckConstraint(
            "capacity >= 1 AND capacity <= 64",
            name=op.f("ck_operational_workers_operational_worker_capacity"),
        ),
        sa.CheckConstraint(
            "kind IN ('agent', 'scheduler')",
            name=op.f("ck_operational_workers_operational_worker_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('online', 'stopping', 'error')",
            name=op.f("ck_operational_workers_operational_worker_status"),
        ),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    for column in ("kind", "status", "last_seen_at"):
        op.create_index(op.f(f"ix_operational_workers_{column}"), "operational_workers", [column])


def downgrade() -> None:
    op.drop_table("operational_workers")
