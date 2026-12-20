from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_provider_credentials import decrypt_provider_credential, encrypt_provider_credential
from .models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIOrchestrationOverride,
    AIPlatformConfiguration,
    AIProviderConfiguration,
    CreditPack,
    SubscriptionPrice,
    SubscriptionTier,
)


# Plan definitions shared by Costruct-hosted and self-hosted deployments.
# ``included_editor_seats`` is the most editors a workspace can buy online,
# including project owners: Team has no practical cap (the 1,000-seat ceiling
# only guards against typing mistakes).  Enterprise adds agreed extras.
# ``price_*_usd`` mirror the current Costruct-hosted list price for one
# editor, for display only; checkout always uses an exact ``SubscriptionPrice``.
MAX_ONLINE_EDITOR_SEATS = 1000
TIER_SEEDS = (
    {"ref_name": "free", "name": "Evaluation", "duration_months": 1, "max_users": 1,
     "max_historical_model_count": 5, "max_historical_time_period": 30,
     "price_monthly_usd": Decimal("0"), "price_yearly_usd": Decimal("0"),
     "max_projects": 1, "max_viewers_per_project": 5, "included_editor_seats": 1,
     "per_seat_price_monthly_usd": None, "sort_order": 0},
    {"ref_name": "pro", "name": "Individual", "duration_months": 1, "max_users": 1,
     "max_historical_model_count": 100, "max_historical_time_period": 365,
     "price_monthly_usd": Decimal("6"), "price_yearly_usd": Decimal("60"),
     "max_projects": None, "max_viewers_per_project": None, "included_editor_seats": 1,
     # Retired: Team costs the same per editor and starts at one editor.
     # The row stays so earlier subscriptions keep resolving.
     "per_seat_price_monthly_usd": None, "sort_order": 1, "is_public": False},
    {"ref_name": "team", "name": "Team", "duration_months": 1, "max_users": None,
     "max_historical_model_count": 200, "max_historical_time_period": 365,
     "price_monthly_usd": Decimal("6"), "price_yearly_usd": Decimal("60"),
     "max_projects": None, "max_viewers_per_project": None,
     "included_editor_seats": MAX_ONLINE_EDITOR_SEATS,
     "per_seat_price_monthly_usd": None, "sort_order": 2},
    {"ref_name": "enterprise", "name": "Enterprise", "duration_months": 12, "max_users": None,
     "max_historical_model_count": None, "max_historical_time_period": None,
     "price_monthly_usd": Decimal("0"), "price_yearly_usd": Decimal("0"),
     "max_projects": None, "max_viewers_per_project": None, "included_editor_seats": 0,
     "per_seat_price_monthly_usd": None, "sort_order": 3},
)

PLAN_KEYS = tuple(str(row["ref_name"]) for row in TIER_SEEDS)
SELF_SERVICE_PLAN_KEYS = ("team",)
# Plans no longer sold.  Their rows stay hidden so earlier subscriptions
# keep reconciling.
RETIRED_PLAN_KEYS = ("pro",)
DEPLOYMENT_TYPES = ("hosted", "self_hosted")
BILLING_CYCLES = ("monthly", "yearly")

# Self-hosted production use is free under the BSL Additional Use Grant for
# organisations with up to three editors.  From four editors, every editor
# needs a paid licence seat.
SELF_HOSTED_FREE_EDITORS = 3
SELF_HOSTED_MIN_PAID_SEATS = SELF_HOSTED_FREE_EDITORS + 1

# Stripe prices are immutable.  A price change is a new catalogue version with
# new Stripe Price IDs; earlier versions stay recognisable for reconciliation.
# 2026-12-r3 replaced the unsold r2 prices: Business was removed and small
# self-hosted teams became free.
CURRENT_PRICE_CATALOG_VERSION = "2026-12-r3"
LEGACY_PRICE_CATALOG_VERSION = "2025-legacy"
PRICING_UNITS = ("workspace", "editor")

# Every current price is per editor (viewers are free).  Annual prices
# include two months free.
HOSTED_PRICE_PER_EDITOR_USD = (Decimal("6"), Decimal("60"))
SELF_HOSTED_PRICE_PER_EDITOR_USD = (Decimal("5"), Decimal("50"))
PRICE_SEEDS = tuple(
    {
        "catalog_version": CURRENT_PRICE_CATALOG_VERSION,
        "plan_key": plan_key,
        "deployment_type": deployment_type,
        "billing_cycle": billing_cycle,
        "pricing_unit": "editor",
        "amount_usd": amount,
    }
    for plan_key, deployment_type, (monthly, yearly) in (
        ("team", "hosted", HOSTED_PRICE_PER_EDITOR_USD),
        ("team", "self_hosted", SELF_HOSTED_PRICE_PER_EDITOR_USD),
    )
    for billing_cycle, amount in (("monthly", monthly), ("yearly", yearly))
)


CREDIT_PACK_SEEDS = (
    {"name": "Starter Pack", "credit_amount_usd": Decimal("5"), "price_usd": Decimal("5"), "sort_order": 0},
    {"name": "Basic Pack", "credit_amount_usd": Decimal("10"), "price_usd": Decimal("10"), "sort_order": 1},
    {"name": "Plus Pack", "credit_amount_usd": Decimal("25"), "price_usd": Decimal("25"), "sort_order": 2},
    {"name": "Power Pack", "credit_amount_usd": Decimal("50"), "price_usd": Decimal("50"), "sort_order": 3},
)

# Direct provider API standard-token prices, USD per 1M tokens. These are
# operational billing inputs, not subscription entitlements, and remain
# effective-dated so later administrator prices can supersede them without
# rewriting usage history.
AI_MODEL_PRICING_SEEDS = (
    {
        "provider": "openai",
        "model_id": "gpt-5.6-luna",
        "rates": {"input_uncached": "0.20", "cache_read_input": "0.02", "output": "1.20"},
        "source": "openai_docs_2026_08_23",
        "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc),
        "effective_to": None,
        "notes": "https://developers.openai.com/api/docs/models/gpt-5.6-luna",
    },
    {
        "provider": "openai",
        "model_id": "gpt-5.6-terra",
        "rates": {"input_uncached": "2.00", "cache_read_input": "0.20", "output": "12.00"},
        "source": "openai_docs_2026_08_23",
        "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc),
        "effective_to": None,
        "notes": "https://developers.openai.com/api/docs/models/gpt-5.6-terra",
    },
    {
        "provider": "openai",
        "model_id": "gpt-5.6-sol",
        "rates": {"input_uncached": "4.00", "cache_read_input": "0.40", "output": "20.00"},
        "source": "openai_docs_2026_08_25",
        "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc),
        "effective_to": None,
        "notes": "https://developers.openai.com/api/docs/models/gpt-5.6-sol",
    },
    {
        "provider": "anthropic", "model_id": "claude-opus-5",
        "rates": {"input_uncached": "5.00", "cache_creation_input_5m": "6.25", "cache_creation_input_1h": "10.00", "cache_read_input": "0.50", "output": "25.00"},
        "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": None,
        "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
    },
    {
        "provider": "anthropic", "model_id": "claude-sonnet-5",
        "rates": {"input_uncached": "2.00", "cache_creation_input_5m": "2.50", "cache_creation_input_1h": "4.00", "cache_read_input": "0.20", "output": "10.00"},
        "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": datetime(2026, 9, 1, tzinfo=timezone.utc),
        "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
    },
    {
        "provider": "anthropic", "model_id": "claude-sonnet-5",
        "rates": {"input_uncached": "3.00", "cache_creation_input_5m": "3.75", "cache_creation_input_1h": "6.00", "cache_read_input": "0.30", "output": "15.00"},
        "source": "anthropic_docs_2026_09_01", "effective_from": datetime(2026, 9, 1, tzinfo=timezone.utc), "effective_to": None,
        "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
    },
    {
        "provider": "anthropic", "model_id": "claude-fable-5",
        "rates": {"input_uncached": "10.00", "cache_creation_input_5m": "12.50", "cache_creation_input_1h": "20.00", "cache_read_input": "1.00", "output": "50.00"},
        "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": None,
        "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
    },
    *(
        {
            "provider": "anthropic", "model_id": model_id,
            "rates": {"input_uncached": "5.00", "cache_creation_input_5m": "6.25", "cache_creation_input_1h": "10.00", "cache_read_input": "0.50", "output": "25.00"},
            "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": None,
            "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
        }
        for model_id in ("claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-opus-4-5-20251101")
    ),
    *(
        {
            "provider": "anthropic", "model_id": model_id,
            "rates": {"input_uncached": "3.00", "cache_creation_input_5m": "3.75", "cache_creation_input_1h": "6.00", "cache_read_input": "0.30", "output": "15.00"},
            "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": None,
            "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
        }
        for model_id in ("claude-sonnet-4-6", "claude-sonnet-4-5-20250929")
    ),
    {
        "provider": "anthropic", "model_id": "claude-haiku-4-5-20251001",
        "rates": {"input_uncached": "1.00", "cache_creation_input_5m": "1.25", "cache_creation_input_1h": "2.00", "cache_read_input": "0.10", "output": "5.00"},
        "source": "anthropic_docs_2026_08_23", "effective_from": datetime(2026, 8, 23, tzinfo=timezone.utc), "effective_to": None,
        "notes": "https://platform.claude.com/docs/en/about-claude/pricing",
    },
)


def stable_catalog_id(kind: str, mode: str, name: str):
    return uuid5(NAMESPACE_URL, f"https://co-struct.ai/{kind}/{mode}/{name}")


def price_seed_key(values: dict) -> str:
    return "/".join((
        str(values["catalog_version"]),
        str(values["plan_key"]),
        str(values["deployment_type"]),
        str(values["billing_cycle"]),
    ))


PLATFORM_AI_SINGLETON_ID = uuid5(
    NAMESPACE_URL,
    "https://co-struct.ai/platform-ai-configuration/platform",
)
SUPPORTED_PRODUCTION_MODELS = frozenset(
    row["model_id"] for row in AI_MODEL_PRICING_SEEDS if row["provider"] == "openai"
)

OPENAI_REASONING_EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"]


async def ensure_release_ai_catalog(session: AsyncSession) -> None:
    """Seed or heal the release-curated OpenAI catalogue without undoing admin disables."""
    existing = {
        row.model_id: row
        for row in await session.scalars(select(AIModelCatalogEntry).where(
            AIModelCatalogEntry.provider == "openai",
        ))
    }
    now = datetime.now(timezone.utc)
    for model_id in sorted(SUPPORTED_PRODUCTION_MODELS):
        item = existing.get(model_id)
        if item is None:
            item = AIModelCatalogEntry(
                provider="openai",
                model_id=model_id,
                status="approved",
                source="release_catalog",
                approved_at=now,
            )
            session.add(item)
        elif item.source == "migration_preapproval_candidate" and item.status == "discovered":
            item.status = "approved"
            item.source = "release_catalog"
            item.approved_at = now
        if item.source == "release_catalog":
            item.display_name = model_id
            item.description = "Release-curated OpenAI model with exact standard-token pricing."
            item.last_seen_at = now
            item.is_available = True
            item.supported_reasoning_efforts = list(OPENAI_REASONING_EFFORTS)
            item.default_reasoning_effort = "medium"
            item.capability_source = "openai-docs-2026-08-23"


async def ensure_openai_provider_configuration(
    session: AsyncSession,
    *,
    encrypted_api_key: str,
    plaintext_api_key: str,
    model_name: str,
    support_model_name: str,
) -> AIProviderConfiguration:
    """Bootstrap the encrypted OpenAI provider row without retaining plaintext."""
    credential = encrypted_api_key.strip()
    if credential:
        decrypt_provider_credential(credential)
    elif plaintext_api_key.strip():
        credential = encrypt_provider_credential(plaintext_api_key.strip())
    else:
        raise ValueError("An encrypted or plaintext OpenAI provider credential is required")

    item = await session.scalar(select(AIProviderConfiguration).where(
        AIProviderConfiguration.provider == "openai",
    ))
    if item is None:
        item = AIProviderConfiguration(
            provider="openai",
            encrypted_api_key=credential,
            is_active=True,
            is_default=True,
            default_model_name=model_name,
            support_model_name=support_model_name,
        )
        session.add(item)
    else:
        if not item.encrypted_api_key:
            item.encrypted_api_key = credential
        if not item.default_model_name:
            item.default_model_name = model_name
        if not item.support_model_name:
            item.support_model_name = support_model_name
    await session.flush()
    return item


async def ensure_default_intent_router_override(session: AsyncSession) -> AIOrchestrationOverride:
    """Install the cheap production router once without undoing later admin choices."""
    item = await session.scalar(select(AIOrchestrationOverride).where(
        AIOrchestrationOverride.role_key == "intent_router",
    ))
    if item is None:
        item = AIOrchestrationOverride(
            role_key="intent_router",
            is_enabled=True,
            provider="openai",
            model_name="gpt-5.6-luna",
            reasoning_effort="low",
        )
        session.add(item)
        await session.flush()
    return item


def _pricing_time_key(value: datetime) -> datetime:
    """Compare effective instants consistently across SQLite and PostgreSQL."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


async def ensure_billing_catalog(session: AsyncSession, mode: str) -> None:
    """Create the original Costruct products without overwriting imported Stripe IDs."""
    if mode not in {"test", "live"}:
        raise ValueError("Billing catalogue mode must be 'test' or 'live'")
    existing_tiers = set(await session.scalars(
        select(SubscriptionTier.ref_name).where(SubscriptionTier.mode == mode)
    ))
    existing_packs = set(await session.scalars(
        select(CreditPack.name).where(CreditPack.mode == mode)
    ))
    existing_prices = {
        price_seed_key({
            "catalog_version": row.catalog_version,
            "plan_key": row.plan_key,
            "deployment_type": row.deployment_type,
            "billing_cycle": row.billing_cycle,
        })
        for row in await session.scalars(
            select(SubscriptionPrice).where(SubscriptionPrice.mode == mode)
        )
    }
    for values in PRICE_SEEDS:
        key = price_seed_key(values)
        if key not in existing_prices:
            # Stripe identifiers are attached only by the guarded catalogue
            # import; an unpriced row is visible but cannot reach checkout.
            session.add(SubscriptionPrice(
                id=stable_catalog_id("subscription-price", mode, key),
                mode=mode,
                currency="usd",
                is_public=True,
                **values,
            ))
    for values in TIER_SEEDS:
        if values["ref_name"] not in existing_tiers:
            session.add(SubscriptionTier(
                id=stable_catalog_id("tier", mode, str(values["ref_name"])),
                mode=mode,
                **values,
            ))
    for values in CREDIT_PACK_SEEDS:
        if values["name"] not in existing_packs:
            session.add(CreditPack(
                id=stable_catalog_id("credit-pack", mode, str(values["name"])),
                mode=mode,
                **values,
            ))
    priced_models = {
        (row.provider, row.model_id, _pricing_time_key(row.effective_from)): row
        for row in await session.scalars(
            select(AIModelPricing).where(
                AIModelPricing.service_tier == "standard",
                AIModelPricing.is_active.is_(True),
            )
        )
    }
    for values in AI_MODEL_PRICING_SEEDS:
        pricing_key = (
            values["provider"],
            values["model_id"],
            _pricing_time_key(values["effective_from"]),
        )
        existing_pricing = priced_models.get(pricing_key)
        if existing_pricing is not None:
            if existing_pricing.source.startswith(("openai_docs_", "anthropic_docs_")):
                existing_pricing.rates = dict(values["rates"])
                existing_pricing.source = str(values["source"])
                existing_pricing.effective_to = values["effective_to"]
                existing_pricing.notes = str(values["notes"])
            continue
        session.add(AIModelPricing(
            provider=values["provider"],
            model_id=values["model_id"],
            service_tier="standard",
            rates=values["rates"],
            source=values["source"],
            effective_from=values["effective_from"],
            effective_to=values["effective_to"],
            notes=values["notes"],
        ))
    await ensure_release_ai_catalog(session)
    await session.flush()


async def ensure_platform_ai_configuration(
    session: AsyncSession,
    *,
    model_name: str = "gpt-5.6-terra",
    reasoning_effort: str = "low",
    max_credit_budget: int = 250,
    allow_file_uploads: bool = True,
    strict: bool = True,
) -> AIPlatformConfiguration:
    """Create the non-secret production AI singleton.

    This legacy singleton contains policy only; encrypted provider credentials
    live in ``AIProviderConfiguration`` rows. Re-running this function
    converges the one canonical policy row without creating duplicates.
    """
    if strict and model_name not in SUPPORTED_PRODUCTION_MODELS:
        raise ValueError(f"Unsupported production OpenAI model: {model_name}")
    if reasoning_effort not in {"none", "low", "medium", "high", "xhigh", "max"}:
        raise ValueError(f"Unsupported reasoning effort: {reasoning_effort}")
    if max_credit_budget <= 0:
        raise ValueError("Platform AI maximum credit budget must be positive")

    item = await session.scalar(select(AIPlatformConfiguration).where(
        AIPlatformConfiguration.singleton_key == "platform",
    ))
    if item is None:
        item = AIPlatformConfiguration(
            id=PLATFORM_AI_SINGLETON_ID,
            singleton_key="platform",
        )
        session.add(item)
    elif strict and item.provider not in {"", "openai"}:
        raise ValueError(
            "Existing platform AI singleton uses an unsupported provider; refusing to overwrite it"
        )

    item.is_enabled = True
    item.provider = "openai"
    item.model_name = model_name
    item.reasoning_effort = reasoning_effort
    item.max_credit_budget = max_credit_budget
    item.allow_file_uploads = allow_file_uploads
    await session.flush()
    return item
