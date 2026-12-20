"""Add provider-boundary AI usage metering.

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "f0a1b2c3d4e5"
down_revision: Union[str, None] = "e9f0a1b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("agent_runs") as batch_op:
        batch_op.add_column(sa.Column("credit_budget", sa.Integer(), nullable=False, server_default="25"))
        batch_op.create_check_constraint(
            op.f("ck_agent_runs_agent_run_credit_budget"),
            "credit_budget > 0 AND credit_budget <= 250",
        )

    op.create_table(
        "ai_usage_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("project_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("agent_run_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("actor_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("reservation_delta", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consumed_credits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("model_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("provider_request_id", sa.String(length=200), nullable=True),
        sa.Column("reason", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('reservation', 'consumption', 'release')",
            name=op.f("ck_ai_usage_events_ai_usage_event_type"),
        ),
        sa.CheckConstraint("consumed_credits >= 0", name=op.f("ck_ai_usage_events_ai_usage_consumed_credits")),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cached_input_tokens >= 0 "
            "AND cached_input_tokens <= input_tokens",
            name=op.f("ck_ai_usage_events_ai_usage_token_counts"),
        ),
        sa.CheckConstraint(
            "(event_type = 'reservation' AND reservation_delta > 0 AND consumed_credits = 0) OR "
            "(event_type = 'consumption' AND reservation_delta <= 0 AND consumed_credits > 0 "
            "AND provider != '' AND provider_request_id IS NOT NULL) OR "
            "(event_type = 'release' AND reservation_delta < 0 AND consumed_credits = 0)",
            name=op.f("ck_ai_usage_events_ai_usage_event_shape"),
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["agent_run_id"], ["agent_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "provider", "provider_request_id"),
    )
    for column in (
        "organization_id", "project_id", "agent_run_id", "actor_id", "event_type", "period_start", "created_at",
    ):
        op.create_index(op.f(f"ix_ai_usage_events_{column}"), "ai_usage_events", [column])


def downgrade() -> None:
    op.drop_table("ai_usage_events")
    with op.batch_alter_table("agent_runs") as batch_op:
        batch_op.drop_constraint(op.f("ck_agent_runs_agent_run_credit_budget"), type_="check")
        batch_op.drop_column("credit_budget")
