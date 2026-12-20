"""Shared Stripe test-mode catalogue fixtures for billing tests."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.billing_catalog_seed import CURRENT_PRICE_CATALOG_VERSION, LEGACY_PRICE_CATALOG_VERSION, ensure_billing_catalog
from app.models import SubscriptionPrice


def current_price_id(plan_key: str, deployment_type: str = "hosted", billing_cycle: str = "monthly") -> str:
    prefix = "price" if deployment_type == "hosted" else "price_self_hosted"
    suffix = "_test" if billing_cycle == "monthly" else "_yearly_test"
    return f"{prefix}_{plan_key}{suffix}"


# Prices sold before the December 2026 catalogue.  Existing subscribers keep
# reconciling against these exact IDs.
LEGACY_PRICES = {
    ("pro", "monthly"): ("price_legacy_pro_test", Decimal("5")),
    ("pro", "yearly"): ("price_legacy_pro_yearly_test", Decimal("50")),
    ("team", "monthly"): ("price_legacy_team_test", Decimal("25")),
    ("team", "yearly"): ("price_legacy_team_yearly_test", Decimal("250")),
}


async def configure_test_prices(session: AsyncSession, *, mode: str = "test") -> None:
    await ensure_billing_catalog(session, mode)
    for price in await session.scalars(select(SubscriptionPrice).where(
        SubscriptionPrice.mode == mode,
        SubscriptionPrice.catalog_version == CURRENT_PRICE_CATALOG_VERSION,
    )):
        price.stripe_price_id = current_price_id(price.plan_key, price.deployment_type, price.billing_cycle)
        price.stripe_product_id = f"prod_{price.plan_key}_{price.deployment_type}_test"
    # Individual was retired from sale in the current catalogue; its rows stay
    # hidden, as in production, so earlier subscriptions keep reconciling.
    retired = {
        row.billing_cycle
        for row in await session.scalars(select(SubscriptionPrice).where(
            SubscriptionPrice.mode == mode,
            SubscriptionPrice.catalog_version == CURRENT_PRICE_CATALOG_VERSION,
            SubscriptionPrice.plan_key == "pro",
        ))
    }
    for cycle, amount in (("monthly", Decimal("6")), ("yearly", Decimal("60"))):
        if cycle in retired:
            continue
        session.add(SubscriptionPrice(
            mode=mode,
            catalog_version=CURRENT_PRICE_CATALOG_VERSION,
            plan_key="pro",
            deployment_type="hosted",
            billing_cycle=cycle,
            pricing_unit="editor",
            amount_usd=amount,
            currency="usd",
            stripe_product_id="prod_pro_hosted_test",
            stripe_price_id=current_price_id("pro", "hosted", cycle),
            is_public=False,
        ))
    existing = {
        (row.plan_key, row.billing_cycle)
        for row in await session.scalars(select(SubscriptionPrice).where(
            SubscriptionPrice.mode == mode,
            SubscriptionPrice.catalog_version == LEGACY_PRICE_CATALOG_VERSION,
        ))
    }
    for (plan_key, cycle), (price_id, amount) in LEGACY_PRICES.items():
        if (plan_key, cycle) in existing:
            continue
        session.add(SubscriptionPrice(
            mode=mode,
            catalog_version=LEGACY_PRICE_CATALOG_VERSION,
            plan_key=plan_key,
            deployment_type="hosted",
            billing_cycle=cycle,
            amount_usd=amount,
            currency="usd",
            stripe_product_id=f"prod_legacy_{plan_key}_test",
            stripe_price_id=price_id,
            is_public=False,
        ))
    await session.flush()
