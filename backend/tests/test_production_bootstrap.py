from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from app.billing_catalog_seed import (
    CREDIT_PACK_SEEDS,
    CURRENT_PRICE_CATALOG_VERSION,
    LEGACY_PRICE_CATALOG_VERSION,
    PRICE_SEEDS,
    TIER_SEEDS,
    ensure_platform_ai_configuration,
)
from app.config import settings
from app.database import SessionLocal
from app.models import (
    AIModelCatalogEntry,
    AIPlatformConfiguration,
    AIProviderConfiguration,
    CreditBalance,
    CreditPack,
    CreditTransaction,
    Organization,
    OrganizationMembership,
    OrganizationSubscription,
    SocialIdentity,
    SubscriptionPrice,
    SubscriptionTier,
    User,
)
from app.production_bootstrap import (
    BillingShellSnapshot,
    BootstrapError,
    LegacyBoundary,
    LegacyTransaction,
    LegacyUser,
    apply_billing_shell,
    apply_catalog,
    bootstrap,
    load_verified_catalog,
    stable_legacy_id,
    validate_catalog_payload,
    validate_catalog_with_stripe,
)


def approved_catalog() -> dict:
    tiers = []
    prices = []
    packs = []
    for mode in ("test", "live"):
        for seed in TIER_SEEDS:
            row = {
                **seed,
                "mode": mode,
                "stripe_product_id": "",
                "stripe_monthly_price_id": "",
                "stripe_yearly_price_id": "",
                "stripe_per_seat_price_id": "",
                "is_public": True,
            }
            for field_name in ("price_monthly_usd", "price_yearly_usd", "per_seat_price_monthly_usd"):
                if row[field_name] is not None:
                    row[field_name] = str(row[field_name])
            tiers.append(row)
        for plan_key, cycle, amount in (
            ("pro", "monthly", "5.00"), ("pro", "yearly", "50.00"),
            ("team", "monthly", "25.00"), ("team", "yearly", "250.00"),
        ):
            prices.append({
                "mode": mode, "catalog_version": LEGACY_PRICE_CATALOG_VERSION, "plan_key": plan_key,
                "deployment_type": "hosted", "billing_cycle": cycle, "amount_usd": amount, "currency": "usd",
                "pricing_unit": "workspace",
                "stripe_product_id": f"prod_{mode}_legacy_{plan_key}",
                "stripe_price_id": f"price_{mode}_legacy_{plan_key}_{cycle}", "is_public": False,
            })
        for seed in PRICE_SEEDS:
            selection = f"{seed['plan_key']}_{seed['deployment_type']}"
            prices.append({
                **seed,
                "amount_usd": str(seed["amount_usd"]),
                "mode": mode,
                "currency": "usd",
                "stripe_product_id": f"prod_{mode}_{selection}",
                "stripe_price_id": f"price_{mode}_{selection}_{seed['billing_cycle']}",
                "is_public": True,
            })
        for seed in CREDIT_PACK_SEEDS:
            slug = str(seed["name"]).lower().replace(" ", "_")
            row = {
                **seed,
                "mode": mode,
                "credit_amount_usd": str(seed["credit_amount_usd"]),
                "price_usd": str(seed["price_usd"]),
                # The original live catalogue has operational price IDs even
                # where its historical product column was blank.
                "stripe_product_id": "",
                "stripe_price_id": f"price_{mode}_{slug}",
                "is_active": True,
            }
            packs.append(row)
    return {
        "format": "costruct-billing-catalog-v2",
        "subscription_tiers": tiers,
        "subscription_prices": prices,
        "credit_packs": packs,
        "ai_model_pricing": [],
    }


class FakeStripeReader:
    def __init__(self, catalog: dict, *, mode: str = "live"):
        livemode = mode == "live"
        self.prices: dict[str, dict] = {}
        self.products: dict[str, dict] = {}
        self.subscriptions: dict[str, dict] = {}
        for row in catalog["subscription_prices"]:
            if row["mode"] != mode:
                continue
            current = row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION
            product_id = row["stripe_product_id"]
            self.products[product_id] = {
                "id": product_id, "active": True, "livemode": livemode,
                "metadata": {"plan_key": row["plan_key"], "deployment_type": row["deployment_type"]} if current else {},
            }
            self.prices[row["stripe_price_id"]] = {
                "id": row["stripe_price_id"],
                "active": True,
                "livemode": livemode,
                "currency": "usd",
                "unit_amount": int(Decimal(str(row["amount_usd"])) * 100),
                "recurring": {"interval": "month" if row["billing_cycle"] == "monthly" else "year"},
                "product": product_id,
                "metadata": {
                    key: row[key] for key in ("plan_key", "deployment_type", "billing_cycle", "catalog_version", "pricing_unit")
                } if current else {},
            }
        for row in catalog["credit_packs"]:
            if row["mode"] != mode:
                continue
            product_id = f"prod_for_{row['stripe_price_id']}"
            self.products[product_id] = {"id": product_id, "active": True, "livemode": livemode}
            self.prices[row["stripe_price_id"]] = {
                "id": row["stripe_price_id"],
                "active": True,
                "livemode": livemode,
                "currency": "usd",
                "unit_amount": int(Decimal(str(row["price_usd"])) * 100),
                "recurring": None,
                "product": product_id,
            }

    async def retrieve_price(self, price_id: str) -> dict:
        return self.prices[price_id]

    async def retrieve_product(self, product_id: str) -> dict:
        return self.products[product_id]

    async def retrieve_subscription(self, subscription_id: str) -> dict:
        return self.subscriptions[subscription_id]


def approved_snapshot() -> BillingShellSnapshot:
    timestamp = datetime(2026, 8, 1, tzinfo=timezone.utc)
    user = LegacyUser(
        source_id="42",
        email="paid-owner@example.net",
        display_name="Paid Owner",
        is_active=True,
        email_verified_at=timestamp,
        google_subject="google-subject-42",
        google_email="paid-owner@example.net",
        created_at=timestamp,
        is_platform_admin=True,
    )
    transactions = []
    sequence = 0

    def add(transaction_type: str, amount: Decimal) -> None:
        nonlocal sequence
        sequence += 1
        transactions.append(LegacyTransaction(
            source_id=f"tx-{sequence}",
            source_user_id="42",
            transaction_type=transaction_type,
            amount=amount,
            balance_after=amount,
            description=f"legacy {transaction_type}",
            reference_id=f"legacy-reference-{sequence}",
            metadata_values={"source": "test"},
            created_at=timestamp,
        ))

    for amount in (Decimal("5"), Decimal("5"), Decimal("5"), Decimal("5"), Decimal("10"), Decimal("10")):
        add("purchase", amount)
    for _ in range(19):
        add("tier_refill", Decimal("5"))
    add("ai_usage", Decimal("-7.727130"))
    for _ in range(96):
        add("ai_usage", Decimal("0"))
    assert Counter(row.transaction_type for row in transactions) == Counter({
        "purchase": 6,
        "tier_refill": 19,
        "ai_usage": 97,
    })
    boundaries = [
        LegacyBoundary(
            source_party_id="party-personal",
            name="Personal workspace",
            source_subscription_id="source-sub-pro",
            plan_key="pro",
            billing_cycle="monthly",
            status="active",
            stripe_customer_id="cus_live_personal",
            stripe_subscription_id="sub_live_personal",
            source_user_ids={"42"},
            balance=Decimal("127.772870"),
            reserved=Decimal("0"),
            lifetime_purchased=Decimal("135.500000"),
            lifetime_consumed=Decimal("7.727130"),
            balance_created_at=timestamp,
            transactions=transactions,
            current_period_end=datetime(2026, 9, 1, tzinfo=timezone.utc),
        ),
        LegacyBoundary(
            source_party_id="party-team",
            name="Team workspace",
            source_subscription_id="source-sub-team",
            plan_key="team",
            billing_cycle="yearly",
            status="active",
            stripe_customer_id="cus_live_team",
            stripe_subscription_id="sub_live_team",
            source_user_ids={"42"},
            balance=Decimal("0"),
            reserved=Decimal("0"),
            lifetime_purchased=Decimal("0"),
            lifetime_consumed=Decimal("0"),
            balance_created_at=timestamp,
            transactions=[],
            current_period_end=datetime(2027, 8, 1, tzinfo=timezone.utc),
        ),
    ]
    return BillingShellSnapshot(users={"42": user}, boundaries=boundaries)


def test_catalog_requires_exact_approved_rows_and_checksum(tmp_path):
    payload = approved_catalog()
    validate_catalog_payload(payload, strict=True)
    path = tmp_path / "catalog.json"
    encoded = (json.dumps(payload, default=str, sort_keys=True) + "\n").encode()
    path.write_bytes(encoded)
    checksum = hashlib.sha256(encoded).hexdigest()
    assert load_verified_catalog(path, checksum)["format"] == "costruct-billing-catalog-v2"
    with pytest.raises(BootstrapError, match="checksum"):
        load_verified_catalog(path, "0" * 64)

    payload["credit_packs"][0]["name"] = "E2E Test Pack"
    with pytest.raises(BootstrapError):
        validate_catalog_payload(payload, strict=True)


async def test_stripe_catalog_validation_is_read_only_and_exact():
    payload = approved_catalog()
    reader = FakeStripeReader(payload)
    await validate_catalog_with_stripe(payload, reader, mode="live")
    reader.prices["price_live_team_hosted_monthly"]["unit_amount"] = 999
    with pytest.raises(BootstrapError, match="wrong amount"):
        await validate_catalog_with_stripe(payload, reader, mode="live")


async def test_stripe_validation_checks_deployment_metadata_and_tolerates_archived_legacy_prices():
    payload = approved_catalog()
    reader = FakeStripeReader(payload)
    # Archiving a replaced legacy price must not break validation.
    reader.prices["price_live_legacy_pro_monthly"]["active"] = False
    reader.products["prod_live_legacy_pro"]["active"] = False
    await validate_catalog_with_stripe(payload, reader, mode="live")

    reader.prices["price_live_team_self_hosted_yearly"]["metadata"]["deployment_type"] = "hosted"
    with pytest.raises(BootstrapError, match="deployment_type metadata"):
        await validate_catalog_with_stripe(payload, reader, mode="live")

    reader = FakeStripeReader(payload)
    reader.prices["price_live_team_hosted_monthly"]["active"] = False
    with pytest.raises(BootstrapError, match="inactive"):
        await validate_catalog_with_stripe(payload, reader, mode="live")

    reader = FakeStripeReader(payload)
    reader.prices["price_live_team_hosted_yearly"]["livemode"] = False
    with pytest.raises(BootstrapError, match="wrong mode"):
        await validate_catalog_with_stripe(payload, reader, mode="live")


def test_catalog_requires_every_exact_deployment_price_and_rejects_enterprise_checkout():
    payload = approved_catalog()
    hosted_team = [
        row for row in payload["subscription_prices"]
        if row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION
        and row["plan_key"] == "team" and row["deployment_type"] == "hosted"
    ]
    assert {row["billing_cycle"]: row["amount_usd"] for row in hosted_team if row["mode"] == "live"} == {
        "monthly": "6", "yearly": "60",
    }
    assert {row["pricing_unit"] for row in hosted_team} == {"editor"}
    # Individual is retired: a current Individual price is accepted only hidden.
    retired = approved_catalog()
    retired["subscription_prices"].append({
        **hosted_team[0], "plan_key": "pro", "stripe_price_id": "price_live_pro_hosted_monthly",
        "stripe_product_id": "prod_live_pro_hosted", "is_public": True,
    })
    with pytest.raises(BootstrapError, match="Retired subscription price"):
        validate_catalog_payload(retired, strict=True)
    retired["subscription_prices"][-1]["is_public"] = False
    validate_catalog_payload(retired, strict=True)

    flat_hosted = approved_catalog()
    for row in flat_hosted["subscription_prices"]:
        if row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION and row["deployment_type"] == "hosted":
            row["pricing_unit"] = "workspace"
    with pytest.raises(BootstrapError, match="differs from the approved catalogue"):
        validate_catalog_payload(flat_hosted, strict=True)

    missing = approved_catalog()
    missing["subscription_prices"] = [
        row for row in missing["subscription_prices"]
        if not (row["plan_key"] == "team" and row["deployment_type"] == "self_hosted" and row["mode"] == "live")
    ]
    with pytest.raises(BootstrapError, match="every current hosted and self-hosted price"):
        validate_catalog_payload(missing, strict=True)

    wrong_amount = approved_catalog()
    next(
        row for row in wrong_amount["subscription_prices"]
        if row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION and row["plan_key"] == "team"
        and row["deployment_type"] == "hosted" and row["billing_cycle"] == "yearly"
    )["amount_usd"] = "1188"
    with pytest.raises(BootstrapError, match="differs from the approved catalogue"):
        validate_catalog_payload(wrong_amount, strict=True)

    enterprise = approved_catalog()
    enterprise["subscription_prices"].append({
        **enterprise["subscription_prices"][-1], "plan_key": "enterprise", "stripe_price_id": "price_enterprise",
    })
    with pytest.raises(BootstrapError, match="Individual or Team"):
        validate_catalog_payload(enterprise, strict=True)

    zero = approved_catalog()
    zero["subscription_prices"][0]["amount_usd"] = "0"
    with pytest.raises(BootstrapError, match="positive"):
        validate_catalog_payload(zero, strict=True)

    tier_price = approved_catalog()
    tier_price["subscription_tiers"][1]["stripe_monthly_price_id"] = "price_on_tier"
    with pytest.raises(BootstrapError, match="belong in subscription_prices"):
        validate_catalog_payload(tier_price, strict=True)


async def test_catalog_import_never_repurposes_an_existing_stripe_price():
    payload = approved_catalog()
    async with SessionLocal() as session:
        await apply_catalog(session, payload)
        await session.commit()
    async with SessionLocal() as session:
        await apply_catalog(session, payload)
        await session.commit()
        rows = list(await session.scalars(select(SubscriptionPrice).where(SubscriptionPrice.mode == "live")))
        assert len(rows) == 8
        legacy = next(row for row in rows if row.stripe_price_id == "price_live_legacy_pro_monthly")
        assert legacy.is_public is False and legacy.amount_usd == Decimal("5")

    changed = approved_catalog()
    next(
        row for row in changed["subscription_prices"]
        if row["stripe_price_id"] == "price_live_team_hosted_monthly"
    )["stripe_price_id"] = "price_live_replacement"
    async with SessionLocal() as session:
        with pytest.raises(BootstrapError, match="different Stripe price"):
            await apply_catalog(session, changed)
        await session.rollback()


async def test_platform_ai_singleton_converges_without_secrets():
    async with SessionLocal() as session:
        first = await ensure_platform_ai_configuration(session, model_name="gpt-5.6-terra")
        await session.commit()
        first_id = first.id
    async with SessionLocal() as session:
        second = await ensure_platform_ai_configuration(session, model_name="gpt-5.6-terra")
        await session.commit()
        assert second.id == first_id
        assert second.provider == "openai"
        assert second.model_name == "gpt-5.6-terra"
        assert await session.scalar(select(func.count(AIPlatformConfiguration.id))) == 1
        assert not hasattr(second, "api_key")


async def test_billing_shell_import_is_exact_and_idempotent():
    payload = approved_catalog()
    snapshot = approved_snapshot()
    async with SessionLocal() as session:
        await apply_catalog(session, payload)
        await apply_billing_shell(session, snapshot)
        await session.commit()
    async with SessionLocal() as session:
        await apply_billing_shell(session, snapshot)
        await session.commit()
        assert await session.scalar(select(func.count(User.id))) == 1
        assert await session.scalar(select(func.count(SocialIdentity.id))) == 1
        assert await session.scalar(select(func.count(Organization.id))) == 2
        assert await session.scalar(select(func.count(OrganizationMembership.id))) == 2
        assert await session.scalar(select(func.count(OrganizationSubscription.id))) == 2
        assert await session.scalar(select(func.count(CreditBalance.id))) == 2
        assert await session.scalar(select(func.count(CreditTransaction.id))) == 123
        admin = await session.scalar(select(User).where(User.is_platform_admin.is_(True)))
        assert admin and admin.id == stable_legacy_id("auth_user", "42")
        assert admin.password_hash.startswith("$argon2")
        opening = await session.scalar(select(CreditTransaction).where(
            CreditTransaction.transaction_type == "promotional_credit",
        ))
        assert opening and opening.amount == Decimal("0.500000")
        assert opening.metadata_values["migration"] == "costruct1_billing_shell"
        refill_count = await session.scalar(select(func.count(CreditTransaction.id)).where(
            CreditTransaction.transaction_type == "tier_refill",
        ))
        assert refill_count == 19


async def test_dry_run_needs_no_stripe_or_provider_key_and_rolls_back(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key_encrypted", None)
    result = await bootstrap(
        catalog=approved_catalog(),
        snapshot=approved_snapshot(),
        model_name="gpt-5.6-terra",
        reader=None,
        validate_stripe=False,
        apply=False,
    )
    assert result["mode"] == "dry-run"
    assert result["launch"] == "billing-shell-migration"
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(User.id))) == 0
        assert await session.scalar(select(func.count(SubscriptionTier.id))) == 0


async def test_fresh_launch_seeds_catalog_and_ai_without_creating_accounts(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider_credential_secret", "bootstrap-test-provider-secret-20260823")
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-bootstrap-test-not-a-live-key"))
    monkeypatch.setattr(settings, "openai_api_key_encrypted", None)
    payload = approved_catalog()
    result = await bootstrap(
        catalog=payload,
        snapshot=None,
        model_name="gpt-5.6-terra",
        reader=FakeStripeReader(payload),
        validate_stripe=True,
        apply=True,
    )

    assert result == {
        "mode": "applied",
        "launch": "fresh",
        "users": 0,
        "organizations": 0,
        "subscriptions": 0,
        "credit_transactions": 0,
    }
    async with SessionLocal() as session:
        assert await session.scalar(select(func.count(SubscriptionTier.id))) == 8
        assert await session.scalar(select(func.count(SubscriptionPrice.id))) == 16
        assert await session.scalar(select(func.count(CreditPack.id))) == 8
        assert await session.scalar(select(func.count(AIPlatformConfiguration.id))) == 1
        assert await session.scalar(select(func.count(AIProviderConfiguration.id))) == 1
        assert await session.scalar(select(func.count(AIModelCatalogEntry.id)).where(
            AIModelCatalogEntry.provider == "openai",
            AIModelCatalogEntry.status == "approved",
            AIModelCatalogEntry.is_available.is_(True),
        )) == 3
        assert await session.scalar(select(func.count(User.id))) == 0
        assert await session.scalar(select(func.count(Organization.id))) == 0
        assert await session.scalar(select(func.count(OrganizationSubscription.id))) == 0


async def test_apply_refuses_to_skip_live_stripe_reconciliation():
    with pytest.raises(BootstrapError, match="Stripe validation"):
        await bootstrap(
            catalog=approved_catalog(),
            snapshot=approved_snapshot(),
            model_name="gpt-5.6-terra",
            reader=None,
            validate_stripe=False,
            apply=True,
        )
