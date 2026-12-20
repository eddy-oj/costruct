"""Fail-closed production deployment readiness checks.

Run this after migrations and production bootstrap data have been applied:

    python -m app.production_readiness

The command only reads application state and Stripe catalogue objects.  It does
not create or modify Stripe resources and it never includes credentials in its
report.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from . import billing
from .ai_model_catalog import valid_pricing_rates
from .ai_provider_credentials import AIProviderCredentialError, decrypt_provider_credential
from .billing_catalog_seed import (
    CREDIT_PACK_SEEDS,
    CURRENT_PRICE_CATALOG_VERSION,
    PRICE_SEEDS,
    TIER_SEEDS,
    price_seed_key,
)
from .config import Settings, settings
from .database import SessionLocal
from .entitlements import EDITOR_SEAT_ENFORCEMENT_POLICY
from .models import (
    AIModelCatalogEntry,
    AIModelPricing,
    AIPlatformConfiguration,
    AIProviderConfiguration,
    CreditPack,
    OrganizationSubscription,
    SubscriptionPrice,
    SubscriptionTier,
)
from .product_catalog import (
    ADDITIONAL_EDITOR_SEATS_FEATURE,
    extra_seat_checkout_available,
    extra_seat_price_configured,
    tier_view,
)

REQUIRED_EDITOR_SEAT_ENFORCEMENT_POLICY = "organization-unique-editor-allowance-v2"
APPROVED_EDITOR_ALLOWANCES = {"free": 1, "pro": 1, "team": 1000}
EDITOR_ALLOWANCE_COPY = {"pro": "One editor", "team": "Any number of editors"}
STRIPE_INTERVALS = {"monthly": "month", "yearly": "year"}

StripeObjectLoader = Callable[[str], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ReadinessCheck:
    name: str
    ok: bool
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReadinessReport:
    checks: tuple[ReadinessCheck, ...]

    @property
    def ready(self) -> bool:
        return all(check.ok for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ready" if self.ready else "not_ready",
            "checks": [asdict(check) for check in self.checks],
        }


@dataclass(frozen=True)
class PriceExpectation:
    label: str
    price_id: str
    unit_amount: int
    recurring_interval: str | None
    configured_product_id: str = ""
    # Current catalogue prices carry plan/deployment metadata and must be
    # active.  Legacy prices may be archived once replaced; they only need to
    # keep reconciling existing subscriptions.
    metadata: tuple[tuple[str, str], ...] = ()
    require_active: bool = True


def _secret_value(value: Any) -> str:
    if value is None:
        return ""
    getter = getattr(value, "get_secret_value", None)
    return str(getter() if getter else value)


def _check_security(config: Settings) -> ReadinessCheck:
    failures: list[str] = []
    parsed_api = urlsplit(config.api_public_origin)
    parsed_frontend = urlsplit(config.frontend_origin)
    if config.environment != "production":
        failures.append("ENVIRONMENT is not production")
    if not config.database_url.startswith(("postgresql+psycopg://", "postgresql+asyncpg://")):
        failures.append("DATABASE_URL is not PostgreSQL")
    if not config.secure_cookies:
        failures.append("secure cookies are disabled")
    if parsed_api.scheme != "https" or not parsed_api.hostname:
        failures.append("API_PUBLIC_ORIGIN is not an absolute HTTPS origin")
    if parsed_frontend.scheme != "https" or not parsed_frontend.hostname:
        failures.append("FRONTEND_ORIGIN is not an absolute HTTPS origin")
    if not config.allowed_host_list or "*" in config.allowed_host_list:
        failures.append("ALLOWED_HOSTS is not restricted")
    if parsed_api.hostname and parsed_api.hostname not in config.allowed_host_list:
        failures.append("API_PUBLIC_ORIGIN host is absent from ALLOWED_HOSTS")
    if config.database_outbound_policy == "allow_all":
        failures.append("database egress is unrestricted")
    if config.database_outbound_policy == "allowlist" and not config.database_allowed_networks:
        failures.append("database egress allowlist has no pinned CIDRs")
    if config.realtime_backend != "postgres":
        failures.append("realtime backend is not PostgreSQL")
    if config.mcp_rate_limit_backend != "postgres":
        failures.append("MCP rate limiting is not PostgreSQL-backed")
    if not config.email_verification_required:
        failures.append("email verification is not required")
    if not config.smtp_starttls:
        failures.append("SMTP STARTTLS is disabled")

    jwt_secret = config.jwt_secret
    database_secret = config.database_connection_secret or ""
    mfa_secret = config.mfa_credential_secret or ""
    ai_provider_secret = config.ai_provider_credential_secret or ""
    worker_secret = config.agent_worker_secret or ""
    metrics_secret = _secret_value(config.metrics_bearer_token)
    named_secrets = {
        "JWT_SECRET": jwt_secret,
        "DATABASE_CONNECTION_SECRET": database_secret,
        "MFA_CREDENTIAL_SECRET": mfa_secret,
        "AI_PROVIDER_CREDENTIAL_SECRET": ai_provider_secret,
        "AGENT_WORKER_SECRET": worker_secret,
        "METRICS_BEARER_TOKEN": metrics_secret,
    }
    for name, value in named_secrets.items():
        if len(value) < 32:
            failures.append(f"{name} is missing or shorter than 32 characters")
    populated = [value for value in named_secrets.values() if value]
    if len(populated) != len(set(populated)):
        failures.append("production secrets are not distinct")

    return ReadinessCheck(
        name="security_configuration",
        ok=not failures,
        detail="Production security configuration is valid" if not failures else "; ".join(failures),
    )


def _check_oauth(config: Settings) -> ReadinessCheck:
    failures: list[str] = []
    providers = {
        "google": (config.google_oauth_client_id, _secret_value(config.google_oauth_client_secret)),
        "microsoft": (config.microsoft_oauth_client_id, _secret_value(config.microsoft_oauth_client_secret)),
        "github": (config.github_oauth_client_id, _secret_value(config.github_oauth_client_secret)),
    }
    for provider in ("google", "microsoft"):
        if not all(providers[provider]):
            failures.append(
                f"{provider.title()} OAuth client ID and secret are required in production"
            )
    for provider, pair in providers.items():
        if bool(pair[0]) != bool(pair[1]):
            failures.append(f"{provider.title()} OAuth is only partially configured")
    callbacks = {
        provider: (
            f"{config.api_public_origin.rstrip('/')}/api/v1/auth/social/{provider}/callback"
        )
        for provider in providers
    }
    return ReadinessCheck(
        name="oauth_configuration",
        ok=not failures,
        detail="Native social authentication is configured" if not failures else "; ".join(failures),
        data={"callbacks": callbacks},
    )


def _check_email(config: Settings) -> ReadinessCheck:
    failures: list[str] = []
    if not config.smtp_host:
        failures.append("SMTP_HOST is missing")
    if not config.smtp_from_address or "@" not in config.smtp_from_address:
        failures.append("SMTP_FROM_ADDRESS is missing or invalid")
    if bool(config.smtp_username) != bool(config.smtp_password):
        failures.append("SMTP username/password are only partially configured")
    if not config.smtp_starttls:
        failures.append("SMTP STARTTLS is disabled")
    return ReadinessCheck(
        name="email_configuration",
        ok=not failures,
        detail="Account email delivery is securely configured" if not failures else "; ".join(failures),
        data={"host": config.smtp_host or "", "port": config.smtp_port},
    )


def _check_provider_credentials(config: Settings) -> tuple[ReadinessCheck, ReadinessCheck]:
    stripe_failures: list[str] = []
    if config.stripe_mode != "live":
        stripe_failures.append("Stripe mode is not live")
    if not config.stripe_secret_key or not config.stripe_secret_key.startswith("sk_live_"):
        stripe_failures.append("live Stripe API key is missing")
    if not config.stripe_webhook_secret or not config.stripe_webhook_secret.startswith("whsec_"):
        stripe_failures.append("Stripe webhook secret is missing")
    stripe_check = ReadinessCheck(
        name="stripe_configuration",
        ok=not stripe_failures,
        detail="Live Stripe credentials are configured" if not stripe_failures else "; ".join(stripe_failures),
    )

    ai_failures: list[str] = []
    if config.agent_provider != "auto":
        ai_failures.append("AGENT_PROVIDER must be auto for database provider resolution")
    if not config.ai_provider_credential_secret or len(config.ai_provider_credential_secret) < 32:
        ai_failures.append("AI provider credential encryption is unavailable")
    ai_check = ReadinessCheck(
        name="ai_provider_configuration",
        ok=not ai_failures,
        detail=(
            "Database-managed AI provider resolution is configured"
            if not ai_failures else "; ".join(ai_failures)
        ),
    )
    return stripe_check, ai_check


def configuration_checks(config: Settings) -> tuple[ReadinessCheck, ...]:
    return (
        _check_security(config),
        _check_oauth(config),
        _check_email(config),
        *_check_provider_credentials(config),
    )


def discover_alembic_heads(config_path: Path | None = None) -> set[str]:
    backend_root = Path(__file__).resolve().parents[1]
    path = config_path or backend_root / "alembic.ini"
    alembic_config = Config(str(path))
    alembic_config.set_main_option("path_separator", "os")
    alembic_config.set_main_option("script_location", str(backend_root / "alembic"))
    return set(ScriptDirectory.from_config(alembic_config).get_heads())


async def _database_and_schema_checks(
    session: AsyncSession,
    expected_revisions: set[str],
    config: Settings,
) -> tuple[ReadinessCheck, ReadinessCheck, ReadinessCheck]:
    try:
        await session.execute(text("SELECT 1"))
        database_check = ReadinessCheck("database", True, "Database is available")
    except Exception as exc:
        await session.rollback()
        return (
            ReadinessCheck("database", False, f"Database probe failed ({type(exc).__name__})"),
            ReadinessCheck("schema_revision", False, "Schema revision was not checked because the database is unavailable"),
            ReadinessCheck(
                "database_runtime_privileges",
                False,
                "Runtime database privileges were not checked because the database is unavailable",
            ),
        )

    try:
        current = set(str(value) for value in await session.scalars(text("SELECT version_num FROM alembic_version")))
    except Exception as exc:
        await session.rollback()
        return (
            database_check,
            ReadinessCheck(
                "schema_revision", False, f"Alembic revision could not be read ({type(exc).__name__})"
            ),
            ReadinessCheck(
                "database_runtime_privileges",
                False,
                "Runtime database privileges were not checked because the schema revision is unavailable",
            ),
        )
    ok = bool(expected_revisions) and current == expected_revisions
    schema_check = ReadinessCheck(
        "schema_revision",
        ok,
        "Database is at the application Alembic head" if ok else "Database revision does not match the application head",
        data={"current": sorted(current), "expected": sorted(expected_revisions)},
    )

    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        privilege_check = ReadinessCheck(
            "database_runtime_privileges",
            True,
            "PostgreSQL runtime privilege verification is skipped outside PostgreSQL",
            data={"dialect": bind.dialect.name},
        )
        return database_check, schema_check, privilege_check

    try:
        identity = (await session.execute(text("""
            SELECT
                current_database() AS database_name,
                current_user AS role_name,
                COALESCE(
                    (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()),
                    FALSE
                ) AS tls,
                has_schema_privilege(current_user, 'public', 'USAGE') AS schema_usage,
                has_schema_privilege(current_user, 'public', 'CREATE') AS schema_create,
                has_database_privilege(current_user, current_database(), 'CREATE') AS database_create,
                role.rolsuper AS is_superuser,
                role.rolcreatedb AS can_create_database,
                role.rolcreaterole AS can_create_role,
                role.rolreplication AS can_replicate,
                role.rolbypassrls AS can_bypass_rls
            FROM pg_roles AS role
            WHERE role.rolname = current_user
        """))).mappings().one()
        all_table_dml = bool(await session.scalar(text("""
            SELECT COALESCE(
                bool_and(has_table_privilege(
                    current_user,
                    format('%I.%I', schemaname, tablename),
                    'SELECT,INSERT,UPDATE,DELETE'
                )),
                FALSE
            )
            FROM pg_tables
            WHERE schemaname = 'public'
        """)))
        all_sequence_usage = bool(await session.scalar(text("""
            SELECT COALESCE(
                bool_and(has_sequence_privilege(
                    current_user,
                    format('%I.%I', sequence_schema, sequence_name),
                    'USAGE,SELECT'
                )),
                TRUE
            )
            FROM information_schema.sequences
            WHERE sequence_schema = 'public'
        """)))
    except Exception as exc:
        await session.rollback()
        privilege_check = ReadinessCheck(
            "database_runtime_privileges",
            False,
            f"Runtime database privileges could not be verified ({type(exc).__name__})",
        )
        return database_check, schema_check, privilege_check

    configured = make_url(config.database_url)
    expected_database = configured.database or ""
    expected_role = configured.username or ""
    expected_host = os.environ.get("COSTRUCT_DATABASE_EXPECTED_HOST", "").strip()
    failures: list[str] = []
    if identity["database_name"] != expected_database:
        failures.append("connected logical database does not match DATABASE_URL")
    if identity["role_name"] != expected_role:
        failures.append("current role does not match the restricted DATABASE_URL role")
    if expected_host and configured.host != expected_host:
        failures.append("configured database host does not match the expected cluster")
    if not identity["tls"]:
        failures.append("database session is not using TLS")
    if not identity["schema_usage"]:
        failures.append("runtime role lacks public-schema usage")
    if identity["schema_create"] or identity["database_create"]:
        failures.append("runtime role can create database or schema objects")
    if any(identity[key] for key in (
        "is_superuser", "can_create_database", "can_create_role", "can_replicate", "can_bypass_rls",
    )):
        failures.append("runtime role has elevated PostgreSQL capabilities")
    if not all_table_dml:
        failures.append("runtime role lacks DML privileges on one or more application tables")
    if not all_sequence_usage:
        failures.append("runtime role lacks usage privileges on one or more application sequences")

    privilege_check = ReadinessCheck(
        "database_runtime_privileges",
        not failures,
        "Runtime database role is least-privileged and connected over TLS"
        if not failures else "; ".join(failures),
        data={
            "database": identity["database_name"],
            "role": identity["role_name"],
            "host": configured.host or "",
            "tls": bool(identity["tls"]),
            "schema_create": bool(identity["schema_create"]),
            "database_create": bool(identity["database_create"]),
            "all_table_dml": all_table_dml,
            "all_sequence_usage": all_sequence_usage,
        },
    )
    return database_check, schema_check, privilege_check


def _decimal_equal(value: Decimal | None, expected: Decimal | None) -> bool:
    return value == expected


def _price_label(price: SubscriptionPrice | dict[str, Any]) -> str:
    get = price.get if isinstance(price, dict) else lambda name: getattr(price, name)
    deployment = "self-hosted" if get("deployment_type") == "self_hosted" else "hosted"
    return f"{deployment} {get('plan_key')} {get('billing_cycle')} ({get('catalog_version')})"


async def _catalog_check(
    session: AsyncSession,
    mode: str,
) -> tuple[ReadinessCheck, list[SubscriptionTier], list[CreditPack], list[SubscriptionPrice]]:
    try:
        tiers = list(await session.scalars(
            select(SubscriptionTier).where(SubscriptionTier.mode == mode).order_by(SubscriptionTier.sort_order)
        ))
        packs = list(await session.scalars(
            select(CreditPack).where(CreditPack.mode == mode).order_by(CreditPack.sort_order)
        ))
        prices = list(await session.scalars(
            select(SubscriptionPrice).where(SubscriptionPrice.mode == mode)
        ))
        subscribed_price_ids = set(await session.scalars(
            select(OrganizationSubscription.stripe_price_id).where(
                OrganizationSubscription.mode == mode,
                OrganizationSubscription.stripe_subscription_id.is_not(None),
                OrganizationSubscription.stripe_price_id.is_not(None),
            )
        ))
    except Exception as exc:
        await session.rollback()
        return ReadinessCheck(
            "billing_catalog", False, f"Billing catalogue could not be read ({type(exc).__name__})"
        ), [], [], []

    failures: list[str] = []
    tier_by_ref = {tier.ref_name: tier for tier in tiers}
    pack_by_name = {pack.name: pack for pack in packs if pack.is_active}
    expected_tier_refs = {str(row["ref_name"]) for row in TIER_SEEDS if row.get("is_public", True)}
    expected_pack_names = {str(row["name"]) for row in CREDIT_PACK_SEEDS}
    public_tier_refs = {tier.ref_name for tier in tiers if tier.is_public}
    if public_tier_refs != expected_tier_refs:
        failures.append("public plan set is not exactly Evaluation, Team, and Enterprise")
    if set(pack_by_name) != expected_pack_names:
        failures.append("active credit-pack set is not exactly the four production packs")

    for expected in TIER_SEEDS:
        ref_name = str(expected["ref_name"])
        tier = tier_by_ref.get(ref_name)
        if tier is None:
            failures.append(f"missing {ref_name} tier")
            continue
        for field_name in (
            "name", "duration_months", "max_users", "max_historical_model_count",
            "max_historical_time_period", "price_monthly_usd", "price_yearly_usd",
            "max_projects", "max_viewers_per_project", "included_editor_seats",
            "per_seat_price_monthly_usd", "sort_order",
        ):
            actual = getattr(tier, field_name)
            wanted = expected[field_name]
            if isinstance(wanted, Decimal) or wanted is None:
                matched = _decimal_equal(actual, wanted)
            else:
                matched = actual == wanted
            if not matched:
                failures.append(f"{ref_name}.{field_name} does not match the production catalogue")

    # Every approved self-service combination must be sellable in this mode.
    current = {
        price_seed_key({
            "catalog_version": price.catalog_version,
            "plan_key": price.plan_key,
            "deployment_type": price.deployment_type,
            "billing_cycle": price.billing_cycle,
        }): price
        for price in prices
        if price.catalog_version == CURRENT_PRICE_CATALOG_VERSION
    }
    for seed in PRICE_SEEDS:
        price = current.get(price_seed_key(seed))
        label = _price_label(seed)
        if price is None:
            failures.append(f"missing {label} price")
            continue
        if price.amount_usd != seed["amount_usd"] or price.currency != "usd":
            failures.append(f"{label} amount does not match the approved price")
        if price.pricing_unit != seed["pricing_unit"]:
            failures.append(f"{label} is not charged per {seed['pricing_unit']}")
        if not price.is_public:
            failures.append(f"{label} is not offered publicly")
        if not price.stripe_price_id or not price.stripe_product_id:
            failures.append(f"{label} is missing its Stripe price or product ID")
    known_price_ids = {price.stripe_price_id for price in prices if price.stripe_price_id}
    unknown = sorted(price_id for price_id in subscribed_price_ids if price_id and price_id not in known_price_ids)
    if unknown:
        failures.append(f"{len(unknown)} existing subscription price(s) are not recognised by the catalogue")

    for expected in CREDIT_PACK_SEEDS:
        name = str(expected["name"])
        pack = pack_by_name.get(name)
        if pack is None:
            failures.append(f"missing {name}")
            continue
        if pack.credit_amount_usd != expected["credit_amount_usd"] or pack.price_usd != expected["price_usd"]:
            failures.append(f"{name} amounts do not match the production catalogue")
        if pack.sort_order != expected["sort_order"]:
            failures.append(f"{name} sort order does not match the production catalogue")
        if not pack.stripe_price_id:
            failures.append(f"{name} is missing its Stripe price ID")

    editor_seat_enforcement_present = (
        EDITOR_SEAT_ENFORCEMENT_POLICY == REQUIRED_EDITOR_SEAT_ENFORCEMENT_POLICY
    )
    if not editor_seat_enforcement_present:
        failures.append("the required editor-seat entitlement policy is not installed")
    allowances_enforced = editor_seat_enforcement_present
    for ref_name, copy in EDITOR_ALLOWANCE_COPY.items():
        tier = tier_by_ref.get(ref_name)
        if tier is None:
            allowances_enforced = False
            continue
        if tier.included_editor_seats != APPROVED_EDITOR_ALLOWANCES[ref_name]:
            allowances_enforced = False
        if copy not in tier_view(tier)["features"]:
            failures.append(f"{tier.name} public copy does not state its editor allowance")

    team = tier_by_ref.get("team")
    team_view = tier_view(team) if team else None
    team_features = set(team_view["features"]) if team_view else set()
    seat_price_configured = bool(team and extra_seat_price_configured(team))
    seat_checkout_available = bool(team and extra_seat_checkout_available(team))
    extra_seat_copy_advertised = ADDITIONAL_EDITOR_SEATS_FEATURE in team_features
    if extra_seat_copy_advertised != seat_checkout_available:
        failures.append("Team extra-seat public copy does not match checkout availability")
    if seat_checkout_available and not seat_price_configured:
        failures.append("Team extra-seat checkout is advertised without complete Stripe price configuration")

    return ReadinessCheck(
        name="billing_catalog",
        ok=not failures,
        detail="Production plans, prices, and credit packs are complete" if not failures else "; ".join(failures),
        data={
            "mode": mode,
            "tiers": len(tiers),
            "catalog_version": CURRENT_PRICE_CATALOG_VERSION,
            "current_prices": len(current),
            "legacy_prices": sum(1 for price in prices if price.catalog_version != CURRENT_PRICE_CATALOG_VERSION),
            "active_credit_packs": len(pack_by_name),
            "editor_seat_enforcement_policy": EDITOR_SEAT_ENFORCEMENT_POLICY,
            "editor_allowances_enforced": allowances_enforced,
            "team_extra_seat_stripe_price_configured": seat_price_configured,
            "team_extra_seat_checkout_available": seat_checkout_available,
            "team_extra_seat_public_copy_advertised": extra_seat_copy_advertised,
        },
    ), tiers, packs, prices


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _ai_database_check(
    session: AsyncSession,
    config: Settings,
    now: datetime,
) -> ReadinessCheck:
    try:
        platform_rows = list(await session.scalars(
            select(AIPlatformConfiguration).where(AIPlatformConfiguration.singleton_key == "platform")
        ))
        provider_rows = list(await session.scalars(select(AIProviderConfiguration)))
        catalog_rows = list(await session.scalars(select(AIModelCatalogEntry)))
        pricing_rows = list(await session.scalars(select(AIModelPricing).where(
            AIModelPricing.service_tier == "standard",
            AIModelPricing.is_active.is_(True),
        )))
    except Exception as exc:
        await session.rollback()
        return ReadinessCheck("ai_database_configuration", False, f"AI configuration could not be read ({type(exc).__name__})")

    failures: list[str] = []
    active_providers = [row for row in provider_rows if row.is_active]
    default_providers = [row for row in active_providers if row.is_default]
    if len(default_providers) != 1:
        failures.append("exactly one active default AI provider is required")
        default_provider = None
    else:
        default_provider = default_providers[0]
    for provider in active_providers:
        if not provider.encrypted_api_key:
            failures.append(f"{provider.provider} has no encrypted provider credential")
            continue
        try:
            if not decrypt_provider_credential(
                provider.encrypted_api_key,
                secret=config.ai_provider_credential_secret,
            ):
                failures.append(f"{provider.provider} has an empty provider credential")
        except AIProviderCredentialError:
            failures.append(f"{provider.provider} provider credential cannot be decrypted")

    platform = platform_rows[0] if len(platform_rows) == 1 else None
    if platform is None:
        failures.append("exactly one platform AI configuration is required")
    elif not platform.is_enabled:
        failures.append("platform AI is disabled")
    if platform is not None and default_provider is not None:
        if platform.provider != default_provider.provider:
            failures.append("platform AI provider does not match the active default provider")
        if platform.model_name != default_provider.default_model_name:
            failures.append("platform AI model does not match the active provider default")
        if platform.support_model_name != default_provider.support_model_name:
            failures.append("platform support model does not match the active provider support model")

    catalog_by_selection = {
        (row.provider, row.model_id): row for row in catalog_rows
    }
    current_by_selection: dict[tuple[str, str], list[AIModelPricing]] = {}
    for row in pricing_rows:
        starts = _aware(row.effective_from) <= now
        ends = row.effective_to is None or _aware(row.effective_to) > now
        if starts and ends:
            current_by_selection.setdefault((row.provider, row.model_id), []).append(row)

    required_selections: list[tuple[str, str, str]] = []
    if default_provider is not None:
        required_selections = [
            (default_provider.provider, default_provider.default_model_name.strip(), "default"),
            (default_provider.provider, default_provider.support_model_name.strip(), "support"),
        ]
    for provider, model_name, purpose in required_selections:
        if not model_name:
            failures.append(f"active provider {purpose} model is missing")
            continue
        catalog = catalog_by_selection.get((provider, model_name))
        if catalog is None or catalog.status != "approved" or not catalog.is_available:
            failures.append(
                f"{purpose} AI model must be approved and available in the provider catalogue"
            )
        current = current_by_selection.get((provider, model_name), [])
        if len(current) != 1:
            failures.append(f"{purpose} AI model must have exactly one current exact price")
            continue
        row = current[0]
        if row.currency != "USD":
            failures.append(f"{purpose} AI model pricing is not USD")
        if not valid_pricing_rates(row.rates):
            failures.append(f"{purpose} AI model contains invalid pricing components")

    return ReadinessCheck(
        name="ai_database_configuration",
        ok=not failures,
        detail=(
            "Encrypted provider credentials, approved models, and exact pricing are complete"
            if not failures else "; ".join(failures)
        ),
        data={
            "active_providers": sorted(row.provider for row in active_providers),
            "default_provider": default_provider.provider if default_provider else "",
            "required_model_count": len(required_selections),
        },
    )


def _price_expectations(
    tiers: Iterable[SubscriptionTier],
    packs: Iterable[CreditPack],
    prices: Iterable[SubscriptionPrice] = (),
) -> list[PriceExpectation]:
    values: list[PriceExpectation] = []
    for price in sorted(prices, key=lambda item: (item.catalog_version, item.plan_key, item.deployment_type, item.billing_cycle)):
        current = price.catalog_version == CURRENT_PRICE_CATALOG_VERSION
        values.append(PriceExpectation(
            _price_label(price),
            price.stripe_price_id,
            int(price.amount_usd * 100),
            STRIPE_INTERVALS[price.billing_cycle],
            price.stripe_product_id,
            metadata=(
                ("plan_key", price.plan_key),
                ("deployment_type", price.deployment_type),
                ("billing_cycle", price.billing_cycle),
                ("catalog_version", price.catalog_version),
                ("pricing_unit", price.pricing_unit),
            ) if current else (),
            # Retired prices (hidden from sale) may be archived in Stripe.
            require_active=current and bool(price.is_public),
        ))
    team = next((tier for tier in tiers if tier.ref_name == "team"), None)
    if (
        team is not None
        and team.per_seat_price_monthly_usd is not None
        and team.stripe_per_seat_price_id
    ):
        values.append(PriceExpectation(
            "team extra seat", team.stripe_per_seat_price_id,
            int(team.per_seat_price_monthly_usd * 100), "month", team.stripe_product_id,
        ))
    for pack in packs:
        if pack.is_active:
            values.append(PriceExpectation(
                pack.name, pack.stripe_price_id, int(pack.price_usd * 100), None, pack.stripe_product_id,
            ))
    return values


async def _default_price_loader(price_id: str) -> dict[str, Any]:
    return billing.as_dict(await billing.client().v1.prices.retrieve_async(price_id))


async def _default_product_loader(product_id: str) -> dict[str, Any]:
    return billing.as_dict(await billing.client().v1.products.retrieve_async(product_id))


async def _stripe_catalog_check(
    config: Settings,
    tiers: list[SubscriptionTier],
    packs: list[CreditPack],
    price_loader: StripeObjectLoader,
    product_loader: StripeObjectLoader,
    prices: list[SubscriptionPrice] | None = None,
) -> ReadinessCheck:
    expectations = _price_expectations(tiers, packs, prices or [])
    if not expectations or any(not item.price_id for item in expectations):
        return ReadinessCheck("stripe_catalog", False, "Stripe validation requires a complete local billing catalogue")

    failures: list[str] = []
    product_ids: set[str] = set()
    active_product_ids: set[str] = set()
    product_metadata: dict[str, dict[str, str]] = {}
    for expected in expectations:
        try:
            price = await price_loader(expected.price_id)
        except Exception as exc:
            failures.append(f"{expected.label} price lookup failed ({type(exc).__name__})")
            continue
        price_product = price.get("product")
        if isinstance(price_product, dict):
            price_product = price_product.get("id")
        price_product_id = str(price_product or "")
        if not price_product_id:
            failures.append(f"{expected.label} price has no product")
        else:
            product_ids.add(price_product_id)
            if expected.require_active:
                active_product_ids.add(price_product_id)
            if expected.metadata:
                wanted = {key: value for key, value in expected.metadata if key in {"plan_key", "deployment_type"}}
                if product_metadata.setdefault(price_product_id, wanted) != wanted:
                    failures.append(f"{expected.label} shares a product with a different plan or deployment")
        if expected.configured_product_id and expected.configured_product_id != price_product_id:
            failures.append(f"{expected.label} price belongs to a different product")
        if expected.require_active and price.get("active") is not True:
            failures.append(f"{expected.label} price is inactive")
        if expected.metadata:
            actual_metadata = price.get("metadata") if isinstance(price.get("metadata"), dict) else {}
            for key, value in expected.metadata:
                if str(actual_metadata.get(key) or "") != value:
                    failures.append(f"{expected.label} price has the wrong {key} metadata")
        if price.get("livemode") is not (config.stripe_mode == "live"):
            failures.append(f"{expected.label} price has the wrong Stripe mode")
        if str(price.get("currency") or "").lower() != "usd":
            failures.append(f"{expected.label} price is not USD")
        if price.get("unit_amount") != expected.unit_amount:
            failures.append(f"{expected.label} amount does not match the local catalogue")
        recurring = price.get("recurring")
        if expected.recurring_interval is None:
            if recurring:
                failures.append(f"{expected.label} must be a one-time price")
        elif not isinstance(recurring, dict) or recurring.get("interval") != expected.recurring_interval or recurring.get("interval_count", 1) != 1:
            failures.append(f"{expected.label} has the wrong recurring interval")

    for product_id in sorted(product_ids):
        try:
            product = await product_loader(product_id)
        except Exception as exc:
            failures.append(f"product {product_id} lookup failed ({type(exc).__name__})")
            continue
        if product_id in active_product_ids and product.get("active") is not True:
            failures.append(f"product {product_id} is inactive")
        if product.get("livemode") is not (config.stripe_mode == "live"):
            failures.append(f"product {product_id} has the wrong Stripe mode")
        actual_metadata = product.get("metadata") if isinstance(product.get("metadata"), dict) else {}
        for key, value in product_metadata.get(product_id, {}).items():
            if str(actual_metadata.get(key) or "") != value:
                failures.append(f"product {product_id} has the wrong {key} metadata")

    return ReadinessCheck(
        name="stripe_catalog",
        ok=not failures,
        detail="Stripe products and prices match the production catalogue" if not failures else "; ".join(failures),
        data={"prices_checked": len(expectations), "products_checked": len(product_ids)},
    )


async def run_production_readiness(
    session: AsyncSession,
    *,
    config: Settings = settings,
    expected_revisions: set[str] | None = None,
    price_loader: StripeObjectLoader | None = None,
    product_loader: StripeObjectLoader | None = None,
    now: datetime | None = None,
) -> ReadinessReport:
    """Run every non-mutating production gate and return all diagnostics."""
    checks = list(configuration_checks(config))
    revisions = expected_revisions if expected_revisions is not None else discover_alembic_heads()
    checks.extend(await _database_and_schema_checks(session, revisions, config))
    catalog_check, tiers, packs, prices = await _catalog_check(session, config.stripe_mode)
    checks.append(catalog_check)
    checks.append(await _ai_database_check(session, config, now or datetime.now(timezone.utc)))
    stripe_configuration_ok = next(check.ok for check in checks if check.name == "stripe_configuration")
    if stripe_configuration_ok and catalog_check.ok:
        checks.append(await _stripe_catalog_check(
            config,
            tiers,
            packs,
            price_loader or _default_price_loader,
            product_loader or _default_product_loader,
            prices,
        ))
    else:
        checks.append(ReadinessCheck(
            "stripe_catalog", False, "Stripe API validation was not attempted because configuration or local catalogue checks failed"
        ))
    return ReadinessReport(tuple(checks))


async def _run_cli(expected_revision: str | None) -> ReadinessReport:
    revisions = {expected_revision} if expected_revision else discover_alembic_heads()
    async with SessionLocal() as session:
        return await run_production_readiness(session, expected_revisions=revisions)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Costruct2 production readiness without mutating state")
    parser.add_argument(
        "--expected-revision",
        help="Override the Alembic head used by the deployment artifact (normally discovered automatically)",
    )
    args = parser.parse_args()
    try:
        report = asyncio.run(_run_cli(args.expected_revision))
    except Exception as exc:
        payload = {
            "status": "not_ready",
            "checks": [{
                "name": "readiness_runner",
                "ok": False,
                "detail": f"Readiness runner failed ({type(exc).__name__})",
                "data": {},
            }],
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
        raise SystemExit(1) from None
    print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    raise SystemExit(0 if report.ready else 1)


if __name__ == "__main__":
    main()
