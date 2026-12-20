"""port original subscription tiers and separate AI credit packs

Revision ID: 4d5e6f7a8b9c
Revises: 3c4d5e6f7a8b
"""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "4d5e6f7a8b9c"
down_revision: Union[str, None] = "3c4d5e6f7a8b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TIERS = (
    ("free", "Free", 1, 1, 5, 30, Decimal("0"), Decimal("0"), 1, 5, 0, None, 0),
    ("pro", "Pro", 1, 1, 50, 365, Decimal("5"), Decimal("50"), 50, None, 0, None, 1),
    ("team", "Team", 1, None, 50, 365, Decimal("25"), Decimal("250"), None, None, 5, Decimal("8"), 2),
    ("enterprise", "Enterprise", 12, None, None, None, Decimal("0"), Decimal("0"), None, None, 0, None, 3),
)
PACKS = (
    ("Starter Pack", Decimal("5"), Decimal("5"), 0),
    ("Basic Pack", Decimal("10"), Decimal("10"), 1),
    ("Plus Pack", Decimal("25"), Decimal("25"), 2),
    ("Power Pack", Decimal("50"), Decimal("50"), 3),
)


def stable_id(kind: str, mode: str, name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://co-struct.ai/{kind}/{mode}/{name}")


def upgrade() -> None:
    now = datetime.now(timezone.utc)
    op.create_table(
        "subscription_tiers",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("ref_name", sa.String(32), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("duration_months", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("max_users", sa.Integer(), nullable=True),
        sa.Column("max_historical_model_count", sa.Integer(), nullable=True),
        sa.Column("max_historical_time_period", sa.Integer(), nullable=True),
        sa.Column("price_monthly_usd", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("price_yearly_usd", sa.Numeric(10, 2), nullable=False, server_default="0"),
        sa.Column("max_projects", sa.Integer(), nullable=True),
        sa.Column("max_viewers_per_project", sa.Integer(), nullable=True),
        sa.Column("included_editor_seats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("per_seat_price_monthly_usd", sa.Numeric(10, 2), nullable=True),
        sa.Column("stripe_product_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("stripe_monthly_price_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("stripe_yearly_price_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("stripe_per_seat_price_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('test', 'live')", name="subscription_tier_mode"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ref_name", "mode"),
    )
    op.create_index("ix_subscription_tiers_ref_name", "subscription_tiers", ["ref_name"])
    op.create_index("ix_subscription_tiers_mode", "subscription_tiers", ["mode"])
    op.create_table(
        "credit_packs",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("credit_amount_usd", sa.Numeric(10, 2), nullable=False),
        sa.Column("price_usd", sa.Numeric(10, 2), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("stripe_product_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("stripe_price_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('test', 'live')", name="credit_pack_mode"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "mode"),
    )
    op.create_index("ix_credit_packs_mode", "credit_packs", ["mode"])
    op.create_index("ix_credit_packs_is_active", "credit_packs", ["is_active"])
    op.create_table(
        "credit_balances",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("balance", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("reserved", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("lifetime_purchased", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("lifetime_consumed", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reserved >= 0", name="credit_balance_reserved_non_negative"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_credit_balances_organization_id", "credit_balances", ["organization_id"], unique=True)
    op.create_table(
        "credit_transactions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("transaction_type", sa.String(24), nullable=False),
        sa.Column("amount", sa.Numeric(12, 6), nullable=False),
        sa.Column("balance_after", sa.Numeric(12, 6), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("reference_id", sa.String(255), nullable=False, server_default=""),
        sa.Column("metadata_values", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("transaction_type IN ('purchase', 'promotional_credit', 'ai_usage', 'refund', 'admin_adjustment', 'expiry')", name="credit_transaction_type"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("organization_id", "user_id", "transaction_type", "reference_id", "created_at"):
        op.create_index(f"ix_credit_transactions_{column}", "credit_transactions", [column])
    op.create_table(
        "credit_reservations",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("reference_id", sa.String(255), nullable=False),
        sa.Column("reserved_amount", sa.Numeric(12, 6), nullable=False),
        sa.Column("settled_amount", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="reserved"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_transaction_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("metadata_values", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('reserved', 'settled', 'released', 'expired')", name="credit_reservation_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["settled_transaction_id"], ["credit_transactions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("organization_id", "user_id", "reference_id", "status", "expires_at"):
        op.create_index(
            f"ix_credit_reservations_{column}",
            "credit_reservations",
            [column],
            unique=column == "reference_id",
        )
    op.create_table(
        "ai_model_pricing",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model_id", sa.String(160), nullable=False),
        sa.Column("service_tier", sa.String(40), nullable=False, server_default="standard"),
        sa.Column("rates", sa.JSON(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("source", sa.String(80), nullable=False, server_default="admin"),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("currency = 'USD'", name="ai_model_pricing_currency"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "model_id", "service_tier", "effective_from"),
    )
    for column in ("provider", "model_id", "service_tier", "effective_from", "is_active"):
        op.create_index(f"ix_ai_model_pricing_{column}", "ai_model_pricing", [column])

    connection = op.get_bind()
    tier_table = sa.table("subscription_tiers", *[
        sa.column(name) for name in (
            "id", "ref_name", "mode", "name", "duration_months", "max_users", "max_historical_model_count",
            "max_historical_time_period", "price_monthly_usd", "price_yearly_usd", "max_projects",
            "max_viewers_per_project", "included_editor_seats", "per_seat_price_monthly_usd", "stripe_product_id",
            "stripe_monthly_price_id", "stripe_yearly_price_id", "stripe_per_seat_price_id", "is_public", "sort_order",
            "created_at", "updated_at",
        )
    ])
    pack_table = sa.table("credit_packs", *[sa.column(name) for name in (
        "id", "name", "mode", "credit_amount_usd", "price_usd", "sort_order", "is_active", "stripe_product_id",
        "stripe_price_id", "created_at", "updated_at",
    )])
    for mode in ("test", "live"):
        for tier in TIERS:
            ref_name, name, duration, max_users, history_count, history_days, monthly, yearly, max_projects, max_viewers, seats, seat_price, order = tier
            connection.execute(tier_table.insert().values(
                id=stable_id("tier", mode, ref_name).hex, ref_name=ref_name, mode=mode, name=name,
                duration_months=duration, max_users=max_users, max_historical_model_count=history_count,
                max_historical_time_period=history_days, price_monthly_usd=float(monthly), price_yearly_usd=float(yearly),
                max_projects=max_projects, max_viewers_per_project=max_viewers, included_editor_seats=seats,
                per_seat_price_monthly_usd=float(seat_price) if seat_price is not None else None, stripe_product_id="", stripe_monthly_price_id="",
                stripe_yearly_price_id="", stripe_per_seat_price_id="", is_public=True, sort_order=order,
                created_at=now, updated_at=now,
            ))
        for name, credits, price, order in PACKS:
            connection.execute(pack_table.insert().values(
                id=stable_id("credit-pack", mode, name).hex, name=name, mode=mode, credit_amount_usd=float(credits),
                price_usd=float(price), sort_order=order, is_active=True, stripe_product_id="", stripe_price_id="",
                created_at=now, updated_at=now,
            ))

    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_constraint(op.f("ck_organizations_organization_plan_key"), type_="check")
    op.execute("UPDATE organizations SET plan_key = CASE plan_key WHEN 'starter' THEN 'free' WHEN 'professional' THEN 'pro' ELSE plan_key END")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.create_check_constraint(op.f("ck_organizations_organization_plan_key"), "plan_key IN ('free', 'pro', 'team', 'enterprise')")
    with op.batch_alter_table("organization_subscriptions") as batch_op:
        batch_op.drop_constraint(op.f("ck_organization_subscriptions_organization_subscription_plan_key"), type_="check")
        batch_op.add_column(sa.Column("billing_cycle", sa.String(10), nullable=False, server_default="monthly"))
    op.execute("UPDATE organization_subscriptions SET plan_key = 'pro' WHERE plan_key = 'professional'")
    with op.batch_alter_table("organization_subscriptions") as batch_op:
        batch_op.create_check_constraint(op.f("ck_organization_subscriptions_organization_subscription_plan_key"), "plan_key IN ('pro', 'team')")

    organizations = sa.table("organizations", sa.column("id"))
    balances = sa.table("credit_balances", *[sa.column(name) for name in (
        "id", "organization_id", "balance", "reserved", "lifetime_purchased", "lifetime_consumed", "created_at", "updated_at",
    )])
    for organization_id in connection.execute(sa.select(organizations.c.id)).scalars():
        connection.execute(balances.insert().values(
            id=uuid.uuid4().hex, organization_id=organization_id, balance=0, reserved=0,
            lifetime_purchased=0, lifetime_consumed=0, created_at=now, updated_at=now,
        ))


def downgrade() -> None:
    with op.batch_alter_table("organization_subscriptions") as batch_op:
        batch_op.drop_constraint(op.f("ck_organization_subscriptions_organization_subscription_plan_key"), type_="check")
    op.execute("UPDATE organization_subscriptions SET plan_key = 'professional' WHERE plan_key IN ('pro', 'team')")
    with op.batch_alter_table("organization_subscriptions") as batch_op:
        batch_op.create_check_constraint(op.f("ck_organization_subscriptions_organization_subscription_plan_key"), "plan_key IN ('professional')")
        batch_op.drop_column("billing_cycle")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_constraint(op.f("ck_organizations_organization_plan_key"), type_="check")
    op.execute("UPDATE organizations SET plan_key = CASE plan_key WHEN 'free' THEN 'starter' WHEN 'pro' THEN 'professional' WHEN 'team' THEN 'enterprise' ELSE plan_key END")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.create_check_constraint(op.f("ck_organizations_organization_plan_key"), "plan_key IN ('starter', 'professional', 'enterprise')")
    op.drop_table("ai_model_pricing")
    op.drop_table("credit_reservations")
    op.drop_table("credit_transactions")
    op.drop_table("credit_balances")
    op.drop_table("credit_packs")
    op.drop_table("subscription_tiers")
