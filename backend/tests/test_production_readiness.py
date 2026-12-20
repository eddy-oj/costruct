from __future__ import annotations

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import select, text

from app.billing_catalog_seed import ensure_billing_catalog
from app.ai_provider_credentials import encrypt_provider_credential
from app.config import Settings
from app.database import SessionLocal, engine
from app.models import (
    AIPlatformConfiguration,
    AIProviderConfiguration,
    CreditPack,
    Organization,
    OrganizationSubscription,
    SubscriptionPrice,
    SubscriptionTier,
)
from app import product_catalog, production_readiness
from app.production_readiness import (
    configuration_checks,
    discover_alembic_heads,
    run_production_readiness,
)


@pytest_asyncio.fixture(autouse=True)
async def cleanup_unmanaged_alembic_table():
    yield
    async with engine.begin() as connection:
        await connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


def production_settings(**overrides) -> Settings:
    values = {
        "environment": "production",
        "database_url": "postgresql+psycopg://costruct2_app:password@private-db/costruct2?sslmode=require",
        "jwt_secret": "jwt-secret-with-more-than-thirty-two-characters",
        "database_connection_secret": "database-secret-with-more-than-thirty-two-characters",
        "mfa_credential_secret": "mfa-secret-with-more-than-thirty-two-characters",
        "ai_provider_credential_secret": "ai-provider-secret-with-more-than-thirty-two-characters",
        "database_outbound_policy": "allowlist",
        "database_allowed_cidrs": "10.0.0.0/8",
        "agent_worker_secret": "worker-secret-with-more-than-thirty-two-characters",
        "metrics_bearer_token": "metrics-token-with-more-than-thirty-two-characters",
        "mcp_rate_limit_backend": "postgres",
        "realtime_backend": "postgres",
        "frontend_origin": "https://co-struct.ai",
        "api_public_origin": "https://co-struct.ai",
        "secure_cookies": True,
        "allowed_hosts": "co-struct.ai",
        "email_verification_required": True,
        "smtp_host": "smtp.example.com",
        "smtp_from_address": "accounts@co-struct.ai",
        "smtp_starttls": True,
        "google_oauth_client_id": "google-client-id",
        "google_oauth_client_secret": SecretStr("google-client-secret"),
        "microsoft_oauth_client_id": "microsoft-client-id",
        "microsoft_oauth_client_secret": SecretStr("microsoft-client-secret"),
        "stripe_mode": "live",
        "stripe_secret_key": "sk_live_production-secret-placeholder",
        "stripe_webhook_secret": "whsec_production-placeholder",
        "openai_model": "gpt-5.6-terra",
        "openai_allowed_models": "gpt-5.6-luna,gpt-5.6-terra,gpt-5.6-sol",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_production_configuration_rejects_plaintext_smtp_and_missing_database_cidr_pinning():
    with pytest.raises(ValueError, match="SMTP_STARTTLS"):
        production_settings(smtp_starttls=False)
    with pytest.raises(ValueError, match="DATABASE_ALLOWED_CIDRS"):
        production_settings(database_allowed_cidrs="")


async def seed_ready_database(revision: str = "readiness-head") -> None:
    async with SessionLocal() as session:
        await session.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
        await session.execute(
            text("INSERT INTO alembic_version (version_num) VALUES (:revision)"),
            {"revision": revision},
        )
        await ensure_billing_catalog(session, "live")
        for price in await session.scalars(select(SubscriptionPrice).where(SubscriptionPrice.mode == "live")):
            selection = f"{price.plan_key}_{price.deployment_type}"
            price.stripe_product_id = f"prod_{selection}"
            price.stripe_price_id = f"price_{selection}_{price.billing_cycle}"
        # An existing subscriber's original hosted Pro price stays recognised.
        session.add(SubscriptionPrice(
            mode="live", catalog_version="2025-legacy", plan_key="pro", deployment_type="hosted",
            billing_cycle="monthly", amount_usd=5, currency="usd", stripe_product_id="prod_legacy_pro",
            stripe_price_id="price_legacy_pro_monthly", is_public=False,
        ))
        packs = list(await session.scalars(select(CreditPack).where(CreditPack.mode == "live")))
        for index, pack in enumerate(packs):
            # The legacy live catalogue did not store product IDs for packs;
            # Stripe price retrieval supplies the authoritative relationship.
            pack.stripe_product_id = ""
            pack.stripe_price_id = f"price_pack_{index}"
        session.add(AIPlatformConfiguration(
            singleton_key="platform",
            is_enabled=True,
            provider="openai",
            model_name="gpt-5.6-terra",
            support_model_name="gpt-5.6-luna",
            reasoning_effort="low",
        ))
        session.add(AIProviderConfiguration(
            provider="openai",
            encrypted_api_key=encrypt_provider_credential(
                "readiness-provider-fixture",
                secret="ai-provider-secret-with-more-than-thirty-two-characters",
            ),
            is_active=True,
            is_default=True,
            default_model_name="gpt-5.6-terra",
            support_model_name="gpt-5.6-luna",
        ))
        # ensure_billing_catalog seeds the release-approved, exactly priced
        # OpenAI catalogue. Reuse those rows so this readiness fixture follows
        # the same idempotent bootstrap path as production.
        await session.commit()


APPROVED_AMOUNTS = {
    ("team", "hosted"): (600, 6_000),
    ("team", "self_hosted"): (500, 5_000),
}


def stripe_loaders():
    prices: dict[str, tuple[int, str | None, str, dict]] = {
        "price_legacy_pro_monthly": (500, "month", "prod_legacy_pro", {}),
        "price_pack_0": (500, None, "prod_pack_0", {}),
        "price_pack_1": (1000, None, "prod_pack_1", {}),
        "price_pack_2": (2500, None, "prod_pack_2", {}),
        "price_pack_3": (5000, None, "prod_pack_3", {}),
    }
    products: dict[str, dict] = {"prod_legacy_pro": {}}
    for (plan_key, deployment_type), (monthly, yearly) in APPROVED_AMOUNTS.items():
        selection = f"{plan_key}_{deployment_type}"
        products[f"prod_{selection}"] = {"plan_key": plan_key, "deployment_type": deployment_type}
        for cycle, amount, interval in (("monthly", monthly, "month"), ("yearly", yearly, "year")):
            prices[f"price_{selection}_{cycle}"] = (amount, interval, f"prod_{selection}", {
                "plan_key": plan_key, "deployment_type": deployment_type,
                "billing_cycle": cycle, "catalog_version": "2026-12-r3",
                "pricing_unit": "editor",
            })

    async def load_price(price_id: str):
        amount, interval, product_id, metadata = prices[price_id]
        return {
            "id": price_id,
            "active": True,
            "livemode": True,
            "currency": "usd",
            "unit_amount": amount,
            "recurring": {"interval": interval, "interval_count": 1} if interval else None,
            "product": product_id,
            "metadata": dict(metadata),
        }

    async def load_product(product_id: str):
        return {"id": product_id, "active": True, "livemode": True, "metadata": dict(products.get(product_id, {}))}

    return load_price, load_product


def test_configuration_checks_require_native_google_email_stripe_and_ai_configuration():
    config = production_settings()
    checks = {check.name: check for check in configuration_checks(config)}

    assert all(check.ok for check in checks.values())
    assert checks["oauth_configuration"].data["callbacks"] == {
        "google": "https://co-struct.ai/api/v1/auth/social/google/callback",
        "microsoft": "https://co-struct.ai/api/v1/auth/social/microsoft/callback",
        "github": "https://co-struct.ai/api/v1/auth/social/github/callback",
    }
    assert "secret" not in str({name: check.data for name, check in checks.items()}).lower()


def test_configuration_checks_report_operational_gaps_without_exposing_values():
    # Construct as development so deliberately incomplete settings can be
    # inspected by the readiness layer instead of rejected by Pydantic first.
    config = Settings(
        _env_file=None,
        environment="development",
        api_public_origin="http://localhost:8010",
        frontend_origin="http://localhost:5173",
        smtp_starttls=False,
        openai_model="gpt-5.6-luna",
    )
    checks = {check.name: check for check in configuration_checks(config)}

    assert not checks["security_configuration"].ok
    assert not checks["oauth_configuration"].ok
    assert not checks["email_configuration"].ok
    assert not checks["stripe_configuration"].ok
    assert not checks["ai_provider_configuration"].ok
    assert "development-secret-change-me-before-production" not in str(checks)


async def test_readiness_passes_at_schema_head_with_complete_seed_and_matching_stripe_catalog():
    await seed_ready_database()
    price_loader, product_loader = stripe_loaders()
    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    assert report.ready
    checks = {check.name: check for check in report.checks}
    assert checks["schema_revision"].data == {
        "current": ["readiness-head"], "expected": ["readiness-head"],
    }
    assert checks["billing_catalog"].data["editor_seat_enforcement_policy"] == (
        "organization-unique-editor-allowance-v2"
    )
    assert checks["billing_catalog"].data["editor_allowances_enforced"] is True
    assert checks["billing_catalog"].data["current_prices"] == 4
    assert checks["billing_catalog"].data["legacy_prices"] == 1
    assert checks["billing_catalog"].data["team_extra_seat_stripe_price_configured"] is False
    assert checks["billing_catalog"].data["team_extra_seat_checkout_available"] is False
    assert checks["billing_catalog"].data["team_extra_seat_public_copy_advertised"] is False
    # 6 current prices + 1 legacy price + 4 credit packs.
    assert checks["stripe_catalog"].data == {"prices_checked": 9, "products_checked": 7}


async def test_readiness_rejects_an_unapproved_or_unpriced_support_model():
    await seed_ready_database()
    price_loader, product_loader = stripe_loaders()
    async with SessionLocal() as session:
        platform = await session.scalar(select(AIPlatformConfiguration).where(
            AIPlatformConfiguration.singleton_key == "platform",
        ))
        provider = await session.scalar(select(AIProviderConfiguration).where(
            AIProviderConfiguration.provider == "openai",
        ))
        assert platform is not None
        assert provider is not None
        platform.support_model_name = "unapproved-support-model"
        provider.support_model_name = "unapproved-support-model"
        await session.commit()

        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    check = next(item for item in report.checks if item.name == "ai_database_configuration")
    assert not check.ok
    assert "support AI model must be approved and available" in check.detail
    assert "support AI model must have exactly one current exact price" in check.detail


async def test_readiness_fails_clearly_for_missing_or_unrecognised_prices():
    await seed_ready_database()
    async with SessionLocal() as session:
        missing = await session.scalar(select(SubscriptionPrice).where(
            SubscriptionPrice.mode == "live",
            SubscriptionPrice.plan_key == "team",
            SubscriptionPrice.deployment_type == "self_hosted",
            SubscriptionPrice.billing_cycle == "yearly",
        ))
        assert missing is not None
        missing.stripe_price_id = ""
        organization = Organization(name="Unknown price workspace")
        session.add(organization)
        await session.flush()
        session.add(OrganizationSubscription(
            organization_id=organization.id, mode="live", plan_key="pro", status="active",
            stripe_subscription_id="sub_unknown_price", stripe_price_id="price_not_in_catalogue",
        ))
        await session.commit()

    price_loader, product_loader = stripe_loaders()
    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )
    assert not report.ready
    check = next(item for item in report.checks if item.name == "billing_catalog")
    assert "self-hosted team yearly (2026-12-r3) is missing its Stripe price or product ID" in check.detail
    assert "1 existing subscription price(s) are not recognised by the catalogue" in check.detail
    stripe = next(item for item in report.checks if item.name == "stripe_catalog")
    assert "not attempted" in stripe.detail


async def test_readiness_rejects_wrong_mode_metadata_and_inactive_current_prices():
    await seed_ready_database()
    price_loader, product_loader = stripe_loaders()

    async def drifted_price_loader(price_id: str):
        value = await price_loader(price_id)
        if price_id == "price_team_self_hosted_monthly":
            value["metadata"]["deployment_type"] = "hosted"
        if price_id == "price_team_hosted_yearly":
            value["livemode"] = False
        if price_id == "price_team_hosted_monthly":
            value["active"] = False
        if price_id == "price_legacy_pro_monthly":
            # Archived legacy prices still reconcile existing subscriptions.
            value["active"] = False
        return value

    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=drifted_price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )
    assert not report.ready
    stripe = next(item for item in report.checks if item.name == "stripe_catalog")
    assert "self-hosted team monthly (2026-12-r3) price has the wrong deployment_type metadata" in stripe.detail
    assert "hosted team yearly (2026-12-r3) price has the wrong Stripe mode" in stripe.detail
    assert "hosted team monthly (2026-12-r3) price is inactive" in stripe.detail
    assert "legacy" not in stripe.detail


async def test_readiness_rejects_extra_seat_copy_when_checkout_is_unavailable(monkeypatch):
    await seed_ready_database()
    team_copy = product_catalog.TIER_COPY["team"]
    monkeypatch.setitem(product_catalog.TIER_COPY, "team", {
        **team_copy,
        "features": [*team_copy["features"], product_catalog.ADDITIONAL_EDITOR_SEATS_FEATURE],
    })
    price_loader, product_loader = stripe_loaders()
    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    assert not report.ready
    check = next(item for item in report.checks if item.name == "billing_catalog")
    assert not check.ok
    assert "public copy does not match checkout availability" in check.detail


async def test_readiness_requires_the_audited_editor_seat_enforcement_policy(monkeypatch):
    await seed_ready_database()
    monkeypatch.setattr(production_readiness, "EDITOR_SEAT_ENFORCEMENT_POLICY", "legacy-unbounded")
    price_loader, product_loader = stripe_loaders()
    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"readiness-head"},
            price_loader=price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    assert not report.ready
    check = next(item for item in report.checks if item.name == "billing_catalog")
    assert not check.ok
    assert "required editor-seat entitlement policy is not installed" in check.detail
    assert check.data["editor_allowances_enforced"] is False


async def test_readiness_fails_on_stale_schema_and_mismatched_stripe_amount():
    await seed_ready_database(revision="stale-head")
    price_loader, product_loader = stripe_loaders()

    async def wrong_price_loader(price_id: str):
        value = await price_loader(price_id)
        if price_id == "price_team_hosted_monthly":
            value["unit_amount"] = 999
        return value

    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"expected-head"},
            price_loader=wrong_price_loader,
            product_loader=product_loader,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    assert not report.ready
    checks = {check.name: check for check in report.checks}
    assert not checks["schema_revision"].ok
    assert checks["schema_revision"].data["current"] == ["stale-head"]
    assert not checks["stripe_catalog"].ok
    assert "hosted team monthly (2026-12-r3) amount" in checks["stripe_catalog"].detail


async def test_readiness_skips_external_stripe_calls_when_local_catalog_is_incomplete():
    calls = 0

    async def should_not_run(_object_id: str):
        nonlocal calls
        calls += 1
        raise AssertionError("external Stripe loader should not be called")

    async with SessionLocal() as session:
        report = await run_production_readiness(
            session,
            config=production_settings(),
            expected_revisions={"anything"},
            price_loader=should_not_run,
            product_loader=should_not_run,
            now=datetime(2026, 8, 23, tzinfo=timezone.utc),
        )

    assert not report.ready
    assert calls == 0
    stripe = next(check for check in report.checks if check.name == "stripe_catalog")
    assert "not attempted" in stripe.detail


def test_packaged_alembic_graph_has_one_deployable_head():
    heads = discover_alembic_heads()
    assert len(heads) == 1
