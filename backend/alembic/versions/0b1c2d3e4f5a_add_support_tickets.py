"""Add platform support tickets and append-only history.

Revision ID: 0b1c2d3e4f5a
Revises: f0a1b2c3d4e5
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "0b1c2d3e4f5a"
down_revision: Union[str, None] = "f0a1b2c3d4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "support_tickets",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_by_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("assigned_to_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("requester_email", sa.String(length=320), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'in_progress', 'waiting_on_requester', 'resolved', 'closed')",
            name=op.f("ck_support_tickets_support_ticket_status"),
        ),
        sa.CheckConstraint(
            "priority IN ('normal', 'high', 'urgent')",
            name=op.f("ck_support_tickets_support_ticket_priority"),
        ),
        sa.ForeignKeyConstraint(["assigned_to_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("organization_id", "created_by_id", "assigned_to_id", "status", "priority"):
        op.create_index(op.f(f"ix_support_tickets_{column}"), "support_tickets", [column])

    op.create_table(
        "support_ticket_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("ticket_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("actor_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('created', 'comment', 'status_changed', 'priority_changed', 'assignment_changed')",
            name=op.f("ck_support_ticket_events_support_ticket_event_type"),
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["ticket_id"], ["support_tickets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("ticket_id", "actor_id", "event_type", "created_at"):
        op.create_index(op.f(f"ix_support_ticket_events_{column}"), "support_ticket_events", [column])


def downgrade() -> None:
    op.drop_table("support_ticket_events")
    op.drop_table("support_tickets")
