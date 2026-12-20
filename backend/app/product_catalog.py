from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .billing_catalog_seed import (
    BILLING_CYCLES,
    CURRENT_PRICE_CATALOG_VERSION,
    DEPLOYMENT_TYPES,
    SELF_HOSTED_FREE_EDITORS,
    SELF_HOSTED_MIN_PAID_SEATS,
    SELF_SERVICE_PLAN_KEYS,
    ensure_billing_catalog,
)
from .models import CreditPack, SubscriptionPrice, SubscriptionTier


TIER_COPY: dict[str, dict[str, Any]] = {
    "free": {
        "description": "For trying Costruct before you depend on it. Not for production use.",
        "features": ["One editor", "One project", "Five project viewers", "Last five version snapshots", "Non-production evaluation only"],
    },
    "pro": {
        "description": "For one professional running real work in a single workspace.",
        "features": ["One editor", "Unlimited projects", "Unlimited viewers", "Last 100 version snapshots"],
    },
    "team": {
        "description": "For one editor or a whole team, working across every project in the workspace.",
        "features": ["Any number of editors", "Unlimited projects", "Unlimited viewers", "Last 200 version snapshots"],
    },
    "enterprise": {
        "description": "Team pricing plus the extras larger organisations ask for, agreed with you.",
        "features": ["Same per-editor pricing", "Support and SLA agreed with you", "Security review and procurement", "Invoicing and contract terms"],
    },
}

DEPLOYMENT_LABELS = {"hosted": "Costruct-hosted", "self_hosted": "Self-hosted"}

ADDITIONAL_EDITOR_SEATS_FEATURE = "Additional editor seats available"

# A Stripe price is only one part of an extra-seat purchase flow. Costruct2
# does not yet have the checkout and webhook reconciliation needed to safely
# change a subscription's seat quantity, so public catalogue responses must
# not advertise that capability. When that workflow is implemented, replace
# this marker with its stable policy/version identifier and retain the
# configuration checks in ``extra_seat_checkout_available``.
EXTRA_SEAT_CHECKOUT_WORKFLOW: str | None = None


def money(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def extra_seat_price_configured(tier: SubscriptionTier) -> bool:
    """Return whether the Team extra-seat Stripe price is fully configured."""
    return bool(
        tier.ref_name == "team"
        and tier.per_seat_price_monthly_usd is not None
        and tier.per_seat_price_monthly_usd > 0
        and tier.stripe_product_id
        and tier.stripe_per_seat_price_id
    )


def extra_seat_checkout_available(tier: SubscriptionTier) -> bool:
    """Return whether a customer can actually buy another editor seat."""
    return bool(EXTRA_SEAT_CHECKOUT_WORKFLOW and extra_seat_price_configured(tier))


def self_hosted_checkout_enabled() -> bool:
    """Whether a self-hosted production licence can be bought and delivered.

    Payment must never be taken before the licence can be issued, so the sale
    stays closed until the operator enables it and a signing key exists.
    """
    from .self_hosted_licence import licence_signing_configured

    return bool(settings.self_hosted_sales_enabled and licence_signing_configured())


def editor_allowance(tier: SubscriptionTier) -> int | None:
    """Most editors the plan allows; ``None`` means no plan cap (Team) or by agreement."""
    if tier.ref_name in {"team", "enterprise"}:
        return None
    return max(0, int(tier.included_editor_seats))


def seat_limit(tier: SubscriptionTier) -> int | None:
    """Most editor seats that can be bought online; ``None`` for Enterprise."""
    if tier.ref_name == "enterprise":
        return None
    return max(1, int(tier.included_editor_seats))


def price_option_view(price: SubscriptionPrice | None, *, checkout_open: bool) -> dict[str, Any] | None:
    if price is None:
        return None
    return {
        "amount_usd": money(price.amount_usd),
        "currency": "usd",
        # ``editor``: the amount is per editor seat; ``workspace``: flat.
        "pricing_unit": price.pricing_unit,
        # Self-hosted licences start at four editors; fewer are free.
        "minimum_seats": SELF_HOSTED_MIN_PAID_SEATS if price.deployment_type == "self_hosted" else 1,
        "catalog_version": price.catalog_version,
        "checkout_available": bool(checkout_open and price.stripe_price_id),
    }


def deployment_prices_view(
    tier: SubscriptionTier,
    prices: list[SubscriptionPrice],
) -> dict[str, Any]:
    by_selection = {
        (price.deployment_type, price.billing_cycle): price
        for price in prices
        if price.plan_key == tier.ref_name
    }
    result: dict[str, Any] = {}
    for deployment_type in DEPLOYMENT_TYPES:
        checkout_open = deployment_type == "hosted" or self_hosted_checkout_enabled()
        if tier.ref_name == "free" or (tier.ref_name == "pro" and deployment_type == "self_hosted"):
            # Self-hosted Individual is free production use under the
            # licence's Additional Use Grant; Evaluation is never production.
            option = {
                "kind": "trial" if deployment_type == "hosted" else "free",
                "monthly": None,
                "yearly": None,
                "from_monthly_usd": None,
                "checkout_available": False,
            }
        elif tier.ref_name == "enterprise":
            option = {
                "kind": "contact",
                "monthly": None,
                "yearly": None,
                "from_monthly_usd": None,
                "checkout_available": False,
            }
        else:
            cycles = {
                cycle: price_option_view(
                    by_selection.get((deployment_type, cycle)), checkout_open=checkout_open,
                )
                for cycle in BILLING_CYCLES
            }
            option = {
                "kind": "subscription",
                **cycles,
                "from_monthly_usd": None,
                "checkout_available": any(
                    item is not None and item["checkout_available"] for item in cycles.values()
                ),
            }
        option["label"] = DEPLOYMENT_LABELS[deployment_type]
        option["free_up_to_editors"] = SELF_HOSTED_FREE_EDITORS if deployment_type == "self_hosted" else None
        result[deployment_type] = option
    return result


def tier_view(tier: SubscriptionTier, prices: list[SubscriptionPrice] | None = None) -> dict[str, Any]:
    copy = TIER_COPY.get(tier.ref_name, {"description": "", "features": []})
    seat_checkout_available = extra_seat_checkout_available(tier)
    features = list(copy["features"])
    if seat_checkout_available:
        features.append(ADDITIONAL_EDITOR_SEATS_FEATURE)
    deployments = deployment_prices_view(tier, prices or [])
    return {
        "id": str(tier.id),
        "key": tier.ref_name,
        "ref_name": tier.ref_name,
        "name": tier.name,
        "description": copy["description"],
        "mode": tier.mode,
        "duration_months": tier.duration_months,
        "price_monthly_usd": money(tier.price_monthly_usd),
        "price_yearly_usd": money(tier.price_yearly_usd),
        "max_users": tier.max_users,
        "max_historical_model_count": tier.max_historical_model_count,
        "max_historical_time_period": tier.max_historical_time_period,
        "max_projects": tier.max_projects,
        "max_viewers_per_project": tier.max_viewers_per_project,
        "included_editor_seats": tier.included_editor_seats,
        "editor_allowance": editor_allowance(tier),
        "seat_limit": seat_limit(tier),
        "per_seat_price_monthly_usd": money(tier.per_seat_price_monthly_usd),
        "is_public": tier.is_public,
        "sort_order": tier.sort_order,
        "self_service": tier.ref_name in SELF_SERVICE_PLAN_KEYS,
        "production_use": tier.ref_name != "free",
        "checkout_available": deployments["hosted"]["checkout_available"],
        "deployments": deployments,
        "extra_seat_checkout_available": seat_checkout_available,
        "features": features,
        "limits": {
            "projects": tier.max_projects,
            "members_per_project": tier.max_viewers_per_project,
            "editors": editor_allowance(tier),
            "ai_credits": None,
        },
    }


def credit_pack_view(pack: CreditPack) -> dict[str, Any]:
    return {
        "id": str(pack.id),
        "name": pack.name,
        "credit_amount_usd": money(pack.credit_amount_usd),
        "price_usd": money(pack.price_usd),
        "sort_order": pack.sort_order,
        "checkout_available": bool(pack.stripe_price_id),
    }


async def current_public_prices(session: AsyncSession, mode: str) -> list[SubscriptionPrice]:
    return list(await session.scalars(
        select(SubscriptionPrice).where(
            SubscriptionPrice.mode == mode,
            SubscriptionPrice.catalog_version == CURRENT_PRICE_CATALOG_VERSION,
            SubscriptionPrice.is_public.is_(True),
        )
    ))


async def public_plan_catalog(session: AsyncSession) -> list[dict[str, Any]]:
    await ensure_billing_catalog(session, settings.stripe_mode)
    tiers = list(await session.scalars(
        select(SubscriptionTier)
        .where(SubscriptionTier.mode == settings.stripe_mode, SubscriptionTier.is_public.is_(True))
        .order_by(SubscriptionTier.sort_order, SubscriptionTier.name)
    ))
    prices = await current_public_prices(session, settings.stripe_mode)
    return [tier_view(tier, prices) for tier in tiers]


async def public_credit_pack_catalog(session: AsyncSession) -> list[dict[str, Any]]:
    await ensure_billing_catalog(session, settings.stripe_mode)
    packs = list(await session.scalars(
        select(CreditPack)
        .where(CreditPack.mode == settings.stripe_mode, CreditPack.is_active.is_(True))
        .order_by(CreditPack.sort_order, CreditPack.name)
    ))
    return [credit_pack_view(pack) for pack in packs]


async def plan_for(session: AsyncSession, key: str) -> dict[str, Any]:
    await ensure_billing_catalog(session, settings.stripe_mode)
    tier = await session.scalar(select(SubscriptionTier).where(
        SubscriptionTier.ref_name == key,
        SubscriptionTier.mode == settings.stripe_mode,
    ))
    if not tier:
        raise ValueError(f"Unknown plan: {key}")
    return tier_view(tier)
