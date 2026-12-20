"""Charge Costruct-hosted plans per editor.

Adds the pricing unit to subscription prices and the paid editor-seat count to
subscriptions.  Existing prices and subscriptions are flat (``workspace``) and
keep no seat count, so nothing already sold changes.  Hosted list prices shown
on plan rows become $6 per editor a month ($60 a year).

Revision ID: r5a6b7c8d9e0
Revises: q4f5a6b7c8d9
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision = "r5a6b7c8d9e0"
down_revision = "q4f5a6b7c8d9"
branch_labels = None
depends_on = None

PREVIOUS_HOSTED_PRICES = {
    "pro": (Decimal("10"), Decimal("100")),
    "team": (Decimal("99"), Decimal("990")),
    "business": (Decimal("349"), Decimal("3490")),
}


def _set_tier_prices(prices: dict[str, tuple[Decimal, Decimal]]) -> None:
    tiers = sa.table(
        "subscription_tiers",
        sa.column("ref_name"),
        sa.column("price_monthly_usd", sa.Numeric(10, 2)),
        sa.column("price_yearly_usd", sa.Numeric(10, 2)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    for ref_name, (monthly, yearly) in prices.items():
        op.get_bind().execute(
            tiers.update()
            .where(tiers.c.ref_name == ref_name)
            .values(price_monthly_usd=monthly, price_yearly_usd=yearly, updated_at=now)
        )


def upgrade() -> None:
    with op.batch_alter_table("subscription_prices") as batch:
        batch.add_column(sa.Column("pricing_unit", sa.String(16), nullable=False, server_default="workspace"))
    with op.batch_alter_table("subscription_prices") as batch:
        batch.create_check_constraint(
            op.f("ck_subscription_prices_subscription_price_pricing_unit"),
            "pricing_unit IN ('workspace', 'editor')",
        )
    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.add_column(sa.Column("seat_quantity", sa.Integer(), nullable=True))
    _set_tier_prices({key: (Decimal("6"), Decimal("60")) for key in PREVIOUS_HOSTED_PRICES})


def downgrade() -> None:
    _set_tier_prices(PREVIOUS_HOSTED_PRICES)
    with op.batch_alter_table("organization_subscriptions") as batch:
        batch.drop_column("seat_quantity")
    with op.batch_alter_table("subscription_prices") as batch:
        batch.drop_constraint(
            op.f("ck_subscription_prices_subscription_price_pricing_unit"), type_="check",
        )
        batch.drop_column("pricing_unit")
