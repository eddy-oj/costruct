"""Add normalized Stripe subscription and webhook lifecycle state.

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-08-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8e9f0a1b2c3"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("plan_source", sa.String(length=16), nullable=False, server_default="system"),
    )
    op.execute("UPDATE organizations SET plan_source = 'manual' WHERE plan_key != 'starter'")
    op.create_index(op.f("ix_organizations_plan_source"), "organizations", ["plan_source"])
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.create_check_constraint(
            op.f("ck_organizations_organization_plan_source"),
            "plan_source IN ('system', 'manual', 'stripe')",
        )

    op.create_table(
        "organization_subscriptions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("plan_key", sa.String(length=32), nullable=False, server_default="professional"),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="checkout_pending"),
        sa.Column("stripe_customer_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_price_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_checkout_session_id", sa.String(length=255), nullable=True),
        sa.Column("checkout_idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("checkout_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('test', 'live')", name=op.f("ck_organization_subscriptions_organization_subscription_mode")),
        sa.CheckConstraint("plan_key IN ('professional')", name=op.f("ck_organization_subscriptions_organization_subscription_plan_key")),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            name="uq_organization_subscriptions_organization_id",
        ),
        # The naming convention derives unnamed multi-column constraints from
        # the first column only.  All three would therefore become
        # ``uq_organization_subscriptions_mode`` on PostgreSQL and a fresh
        # migration would fail on the second constraint.
        sa.UniqueConstraint(
            "mode",
            "stripe_checkout_session_id",
            name="uq_organization_subscriptions_mode_checkout_session",
        ),
        sa.UniqueConstraint(
            "mode",
            "stripe_customer_id",
            name="uq_organization_subscriptions_mode_customer",
        ),
        sa.UniqueConstraint(
            "mode",
            "stripe_subscription_id",
            name="uq_organization_subscriptions_mode_subscription",
        ),
    )
    for column in ("organization_id", "mode", "status", "stripe_customer_id", "stripe_subscription_id"):
        op.create_index(op.f(f"ix_organization_subscriptions_{column}"), "organization_subscriptions", [column])

    op.create_table(
        "billing_webhook_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider_event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("object_id", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("livemode", sa.Boolean(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("event_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="processing"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("last_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('processing', 'succeeded', 'ignored', 'failed', 'rejected')",
            name=op.f("ck_billing_webhook_events_billing_webhook_event_status"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "livemode",
            "provider_event_id",
            name="uq_billing_webhook_events_livemode_provider_event",
        ),
    )
    for column in ("provider_event_id", "event_type", "livemode", "event_created_at", "status"):
        op.create_index(op.f(f"ix_billing_webhook_events_{column}"), "billing_webhook_events", [column])


def downgrade() -> None:
    op.drop_table("billing_webhook_events")
    op.drop_table("organization_subscriptions")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_constraint(op.f("ck_organizations_organization_plan_source"), type_="check")
    op.drop_index(op.f("ix_organizations_plan_source"), table_name="organizations")
    op.drop_column("organizations", "plan_source")
