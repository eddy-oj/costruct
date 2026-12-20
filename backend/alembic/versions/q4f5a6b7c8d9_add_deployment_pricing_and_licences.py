"""Add the Business plan, deployment-aware prices, and self-hosted licences.

Existing subscriptions keep their original Stripe Price IDs: the Pro and Team
prices already attached to ``subscription_tiers`` are copied into
``subscription_prices`` as non-public legacy rows so webhooks and scheduled
reconciliation continue to recognise them.  No subscription is moved to a new
price.

Revision ID: q4f5a6b7c8d9
Revises: p3e4f5a6b7c8
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision = "q4f5a6b7c8d9"
down_revision = "p3e4f5a6b7c8"
branch_labels = None
depends_on = None

LEGACY_VERSION = "2025-legacy"

# Plan definitions as approved on 4 December 2026.  ``included_editor_seats``
# is now the total editor allowance, including project owners.
TIER_DEFINITIONS = {
    "free": {"name": "Evaluation", "max_users": 1, "max_historical_model_count": 5,
             "max_historical_time_period": 30, "price_monthly_usd": Decimal("0"),
             "price_yearly_usd": Decimal("0"), "max_projects": 1, "max_viewers_per_project": 5,
             "included_editor_seats": 1, "per_seat_price_monthly_usd": None, "sort_order": 0,
             "duration_months": 1},
    "pro": {"name": "Individual", "max_users": 1, "max_historical_model_count": 100,
            "max_historical_time_period": 365, "price_monthly_usd": Decimal("10"),
            "price_yearly_usd": Decimal("100"), "max_projects": None, "max_viewers_per_project": None,
            "included_editor_seats": 1, "per_seat_price_monthly_usd": None, "sort_order": 1,
            "duration_months": 1},
    "team": {"name": "Team", "max_users": None, "max_historical_model_count": 200,
             "max_historical_time_period": 365, "price_monthly_usd": Decimal("99"),
             "price_yearly_usd": Decimal("990"), "max_projects": None, "max_viewers_per_project": None,
             "included_editor_seats": 10, "per_seat_price_monthly_usd": None, "sort_order": 2,
             "duration_months": 1},
    "business": {"name": "Business", "max_users": None, "max_historical_model_count": 500,
                 "max_historical_time_period": 365, "price_monthly_usd": Decimal("349"),
                 "price_yearly_usd": Decimal("3490"), "max_projects": None, "max_viewers_per_project": None,
                 "included_editor_seats": 50, "per_seat_price_monthly_usd": None, "sort_order": 3,
                 "duration_months": 1},
    "enterprise": {"name": "Enterprise", "max_users": None, "max_historical_model_count": None,
                   "max_historical_time_period": None, "price_monthly_usd": Decimal("0"),
                   "price_yearly_usd": Decimal("0"), "max_projects": None, "max_viewers_per_project": None,
                   "included_editor_seats": 0, "per_seat_price_monthly_usd": None, "sort_order": 4,
                   "duration_months": 12},
}


def stable_id(kind: str, mode: str, name: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"https://co-struct.ai/{kind}/{mode}/{name}")


def upgrade() -> None:
    with op.batch_alter_table("organizations") as batch:
        batch.drop_constraint(op.f("ck_organizations_organization_plan_key"), type_="check")
        batch.drop_constraint(
            op.f("ck_organizations_organization_entitlement_override_plan_key"), type_="check",
        )
        batch.add_column(sa.Column(
            "entitlement_override_deployment_type", sa.String(16), nullable=False, server_default="hosted",
        ))
    with op.batch_alter_table("organizations") as batch:
        batch.create_check_constraint(
            op.f("ck_organizations_organization_plan_key"),
            "plan_key IN ('free', 'pro', 'team', 'business', 'enterprise')",
        )
        batch.create_check_constraint(
            op.f("ck_organizations_organization_entitlement_override_plan_key"),
            "entitlement_override_plan_key IS NULL OR "
            "entitlement_override_plan_key IN ('free', 'pro', 'team', 'business', 'enterprise')",
        )
        batch.create_check_constraint(
            op.f("ck_organizations_organization_entitlement_override_deployment_type"),
            "entitlement_override_deployment_type IN ('hosted', 'self_hosted')",
        )

    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.drop_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_plan_key"), type_="check",
        )
        batch.add_column(sa.Column("deployment_type", sa.String(16), nullable=False, server_default="hosted"))
        batch.add_column(sa.Column("catalog_version", sa.String(40), nullable=False, server_default=""))
    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.create_check_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_plan_key"),
            "plan_key IN ('pro', 'team', 'business')",
        )
        batch.create_check_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_deployment_type"),
            "deployment_type IN ('hosted', 'self_hosted')",
        )
        batch.create_index(
            op.f("ix_organization_subscriptions_deployment_type"), ["deployment_type"],
        )

    op.create_table(
        "subscription_prices",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("catalog_version", sa.String(40), nullable=False),
        sa.Column("plan_key", sa.String(32), nullable=False),
        sa.Column("deployment_type", sa.String(16), nullable=False),
        sa.Column("billing_cycle", sa.String(10), nullable=False),
        sa.Column("amount_usd", sa.Numeric(10, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("stripe_product_id", sa.String(255), nullable=False),
        sa.Column("stripe_price_id", sa.String(255), nullable=False),
        sa.Column("is_public", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('test', 'live')", name=op.f("ck_subscription_prices_subscription_price_mode")),
        sa.CheckConstraint(
            "plan_key IN ('pro', 'team', 'business')",
            name=op.f("ck_subscription_prices_subscription_price_plan_key"),
        ),
        sa.CheckConstraint(
            "deployment_type IN ('hosted', 'self_hosted')",
            name=op.f("ck_subscription_prices_subscription_price_deployment_type"),
        ),
        sa.CheckConstraint(
            "billing_cycle IN ('monthly', 'yearly')",
            name=op.f("ck_subscription_prices_subscription_price_billing_cycle"),
        ),
        sa.CheckConstraint("currency = 'usd'", name=op.f("ck_subscription_prices_subscription_price_currency")),
        sa.CheckConstraint(
            "amount_usd > 0", name=op.f("ck_subscription_prices_subscription_price_amount_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscription_prices")),
        sa.UniqueConstraint(
            "mode", "catalog_version", "plan_key", "deployment_type", "billing_cycle",
            name="uq_subscription_prices_catalog_selection",
        ),
    )
    for column in ("mode", "catalog_version", "plan_key", "deployment_type", "is_public"):
        op.create_index(op.f(f"ix_subscription_prices_{column}"), "subscription_prices", [column])
    op.create_index(
        "uq_subscription_prices_mode_stripe_price",
        "subscription_prices",
        ["mode", "stripe_price_id"],
        unique=True,
        sqlite_where=sa.text("stripe_price_id <> ''"),
        postgresql_where=sa.text("stripe_price_id <> ''"),
    )

    op.create_table(
        "self_hosted_licences",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("plan_key", sa.String(32), nullable=False),
        sa.Column("billing_cycle", sa.String(10), nullable=False),
        sa.Column("editor_allowance", sa.Integer(), nullable=True),
        sa.Column("update_channel", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("stripe_subscription_id", sa.String(255), nullable=True),
        sa.Column("stripe_price_id", sa.String(255), nullable=False),
        sa.Column("catalog_version", sa.String(40), nullable=False),
        sa.Column("paid_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updates_covered_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_covered_release", sa.String(64), nullable=False),
        sa.Column("lapsed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('test', 'live')", name=op.f("ck_self_hosted_licences_self_hosted_licence_mode")),
        sa.CheckConstraint(
            "source IN ('stripe', 'manual')", name=op.f("ck_self_hosted_licences_self_hosted_licence_source"),
        ),
        sa.CheckConstraint(
            "plan_key IN ('pro', 'team', 'business', 'enterprise')",
            name=op.f("ck_self_hosted_licences_self_hosted_licence_plan_key"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'lapsed')", name=op.f("ck_self_hosted_licences_self_hosted_licence_status"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE",
            name=op.f("fk_self_hosted_licences_organization_id_organizations"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_self_hosted_licences")),
        sa.UniqueConstraint("mode", "stripe_subscription_id", name="uq_self_hosted_licences_mode_subscription"),
    )
    for column in ("organization_id", "mode", "status"):
        op.create_index(op.f(f"ix_self_hosted_licences_{column}"), "self_hosted_licences", [column])
    op.create_index(
        "uq_self_hosted_licences_manual_organization",
        "self_hosted_licences",
        ["organization_id"],
        unique=True,
        sqlite_where=sa.text("source = 'manual'"),
        postgresql_where=sa.text("source = 'manual'"),
    )

    connection = op.get_bind()
    now = datetime.now(timezone.utc)
    money = sa.Numeric(10, 2)
    typed = {
        "price_monthly_usd": money, "price_yearly_usd": money, "per_seat_price_monthly_usd": money,
        "amount_usd": money, "created_at": sa.DateTime(timezone=True), "updated_at": sa.DateTime(timezone=True),
        "is_public": sa.Boolean(),
    }
    tiers = sa.table("subscription_tiers", *[sa.column(name, typed.get(name)) for name in (
        "id", "ref_name", "mode", "name", "duration_months", "max_users", "max_historical_model_count",
        "max_historical_time_period", "price_monthly_usd", "price_yearly_usd", "max_projects",
        "max_viewers_per_project", "included_editor_seats", "per_seat_price_monthly_usd",
        "stripe_product_id", "stripe_monthly_price_id", "stripe_yearly_price_id",
        "stripe_per_seat_price_id", "is_public", "sort_order", "created_at", "updated_at",
    )])
    prices = sa.table("subscription_prices", *[sa.column(name, typed.get(name)) for name in (
        "id", "mode", "catalog_version", "plan_key", "deployment_type", "billing_cycle", "amount_usd",
        "currency", "stripe_product_id", "stripe_price_id", "is_public", "created_at", "updated_at",
    )])
    subscriptions = sa.table("organization_subscriptions", sa.column("stripe_price_id"), sa.column("catalog_version"), sa.column("mode"))

    rows = connection.execute(sa.select(
        tiers.c.ref_name, tiers.c.mode, tiers.c.price_monthly_usd, tiers.c.price_yearly_usd,
        tiers.c.stripe_product_id, tiers.c.stripe_monthly_price_id, tiers.c.stripe_yearly_price_id,
    )).all()
    modes_with_tiers: set[str] = set()
    for ref_name, mode, monthly, yearly, product_id, monthly_id, yearly_id in rows:
        modes_with_tiers.add(mode)
        if ref_name not in {"pro", "team"}:
            continue
        for cycle, amount, price_id in (("monthly", monthly, monthly_id), ("yearly", yearly, yearly_id)):
            if not price_id or not amount or Decimal(str(amount)) <= 0:
                continue
            key = f"{LEGACY_VERSION}/{ref_name}/hosted/{cycle}"
            connection.execute(prices.insert().values(
                id=stable_id("subscription-price", mode, key).hex, mode=mode,
                catalog_version=LEGACY_VERSION, plan_key=ref_name, deployment_type="hosted",
                billing_cycle=cycle, amount_usd=Decimal(str(amount)), currency="usd",
                stripe_product_id=product_id or "", stripe_price_id=price_id, is_public=False,
                created_at=now, updated_at=now,
            ))
            connection.execute(
                subscriptions.update()
                .where(subscriptions.c.mode == mode, subscriptions.c.stripe_price_id == price_id)
                .values(catalog_version=LEGACY_VERSION)
            )

    for mode in sorted(modes_with_tiers):
        existing = set(connection.execute(
            sa.select(tiers.c.ref_name).where(tiers.c.mode == mode)
        ).scalars())
        for ref_name, values in TIER_DEFINITIONS.items():
            if ref_name in existing:
                connection.execute(
                    tiers.update()
                    .where(tiers.c.mode == mode, tiers.c.ref_name == ref_name)
                    .values(updated_at=now, **values)
                )
            else:
                connection.execute(tiers.insert().values(
                    id=stable_id("tier", mode, ref_name).hex, ref_name=ref_name, mode=mode,
                    stripe_product_id="", stripe_monthly_price_id="", stripe_yearly_price_id="",
                    stripe_per_seat_price_id="", is_public=True, created_at=now, updated_at=now,
                    **values,
                ))


def downgrade() -> None:
    connection = op.get_bind()
    connection.execute(sa.text("DELETE FROM subscription_tiers WHERE ref_name = 'business'"))
    connection.execute(sa.text(
        "UPDATE organizations SET plan_key = 'team' WHERE plan_key = 'business'"
    ))
    connection.execute(sa.text(
        "UPDATE organizations SET entitlement_override_plan_key = 'team' "
        "WHERE entitlement_override_plan_key = 'business'"
    ))
    connection.execute(sa.text(
        "DELETE FROM organization_subscriptions WHERE plan_key = 'business' OR deployment_type = 'self_hosted'"
    ))
    op.drop_index("uq_self_hosted_licences_manual_organization", table_name="self_hosted_licences")
    for column in ("organization_id", "mode", "status"):
        op.drop_index(op.f(f"ix_self_hosted_licences_{column}"), table_name="self_hosted_licences")
    op.drop_table("self_hosted_licences")
    op.drop_index("uq_subscription_prices_mode_stripe_price", table_name="subscription_prices")
    for column in ("mode", "catalog_version", "plan_key", "deployment_type", "is_public"):
        op.drop_index(op.f(f"ix_subscription_prices_{column}"), table_name="subscription_prices")
    op.drop_table("subscription_prices")

    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.drop_index(op.f("ix_organization_subscriptions_deployment_type"))
        batch.drop_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_deployment_type"), type_="check",
        )
        batch.drop_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_plan_key"), type_="check",
        )
        batch.drop_column("catalog_version")
        batch.drop_column("deployment_type")
    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.create_check_constraint(
            op.f("ck_organization_subscriptions_organization_subscription_plan_key"),
            "plan_key IN ('pro', 'team')",
        )
    with op.batch_alter_table("organizations") as batch:
        batch.drop_constraint(
            op.f("ck_organizations_organization_entitlement_override_deployment_type"), type_="check",
        )
        batch.drop_constraint(op.f("ck_organizations_organization_plan_key"), type_="check")
        batch.drop_constraint(
            op.f("ck_organizations_organization_entitlement_override_plan_key"), type_="check",
        )
        batch.drop_column("entitlement_override_deployment_type")
    with op.batch_alter_table("organizations") as batch:
        batch.create_check_constraint(
            op.f("ck_organizations_organization_plan_key"),
            "plan_key IN ('free', 'pro', 'team', 'enterprise')",
        )
        batch.create_check_constraint(
            op.f("ck_organizations_organization_entitlement_override_plan_key"),
            "entitlement_override_plan_key IS NULL OR "
            "entitlement_override_plan_key IN ('free', 'pro', 'team', 'enterprise')",
        )
