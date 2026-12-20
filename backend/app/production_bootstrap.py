"""Strict, idempotent bootstrap for the Costruct2 production database.

The billing catalogue is a non-secret, checksummed export from the original
application. Billing-shell data is read directly from the original database in
a repeatable-read, read-only transaction so user/billing PII never needs to be
written to an intermediate file.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

import stripe
from sqlalchemy import Connection, create_engine, inspect, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncSession

from .ai_provider_credentials import AIProviderCredentialError
from .billing import ENTITLED_STATUSES, as_dict, stripe_id
from .billing_catalog_seed import (
    BILLING_CYCLES,
    CREDIT_PACK_SEEDS,
    CURRENT_PRICE_CATALOG_VERSION,
    DEPLOYMENT_TYPES,
    LEGACY_PRICE_CATALOG_VERSION,
    PRICE_SEEDS,
    RETIRED_PLAN_KEYS,
    TIER_SEEDS,
    ensure_billing_catalog,
    price_seed_key,
    ensure_default_intent_router_override,
    ensure_openai_provider_configuration,
    ensure_platform_ai_configuration,
)
from .config import settings
from .database import SessionLocal
from .models import (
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
from .security import hash_password


# v2 moves Stripe recurring prices out of tier rows into an explicit,
# deployment-aware price list that also preserves legacy price IDs.
CATALOG_FORMAT = "costruct-billing-catalog-v2"
STRIPE_INTERVALS = {"monthly": "month", "yearly": "year"}
CURRENT_PRICE_METADATA_FIELDS = ("plan_key", "deployment_type", "billing_cycle", "catalog_version", "pricing_unit")
CONFIRMATION = "bootstrap-production"
FRESH_CONFIRMATION = "bootstrap-fresh-production"
SUPPORTED_TRANSACTION_TYPES = frozenset({
    "purchase",
    "promotional_credit",
    "tier_refill",
    "ai_usage",
    "refund",
    "admin_adjustment",
    "expiry",
})
EXPECTED_TRANSACTION_COUNTS = Counter({"ai_usage": 97, "purchase": 6, "tier_refill": 19})
EXPECTED_BALANCE = Decimal("127.772870")
EXPECTED_PURCHASED = Decimal("135.500000")
EXPECTED_CONSUMED = Decimal("7.727130")


class BootstrapError(RuntimeError):
    """A fail-closed production bootstrap validation failure."""


def stable_legacy_id(table: str, primary_key: Any) -> UUID:
    """Map an original primary key to a stable, namespaced Costruct2 UUID."""
    return uuid5(NAMESPACE_URL, f"https://co-struct.ai/legacy/{table}/{primary_key}")


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value or "0")).quantize(Decimal("0.000001"))


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _json_object(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise BootstrapError("Legacy credit transaction metadata is not a JSON object")
    return dict(value)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_verified_catalog(path: Path, expected_sha256: str) -> dict[str, Any]:
    if not path.is_file():
        raise BootstrapError("Billing catalogue file does not exist")
    expected = expected_sha256.removeprefix("sha256:").strip().lower()
    if len(expected) != 64 or any(character not in "0123456789abcdef" for character in expected):
        raise BootstrapError("A valid expected SHA-256 is required for the billing catalogue")
    actual = file_sha256(path)
    if not secrets.compare_digest(actual, expected):
        raise BootstrapError("Billing catalogue checksum does not match the approved export")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BootstrapError("Billing catalogue is not valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise BootstrapError("Billing catalogue root must be a JSON object")
    validate_catalog_payload(payload, strict=True)
    return payload


def _seed_by_ref() -> dict[str, dict[str, Any]]:
    return {str(row["ref_name"]): dict(row) for row in TIER_SEEDS}


def _pack_seed_by_name() -> dict[str, dict[str, Any]]:
    return {str(row["name"]): dict(row) for row in CREDIT_PACK_SEEDS}


def _require_exact_number(row: dict[str, Any], field_name: str, expected: Any) -> None:
    actual = row.get(field_name)
    if expected is None:
        if actual is not None:
            raise BootstrapError(f"Catalogue field {field_name} must be null")
        return
    if isinstance(expected, Decimal):
        if Decimal(str(actual)) != expected:
            raise BootstrapError(f"Catalogue field {field_name} differs from the approved Costruct value")
    elif actual != expected:
        raise BootstrapError(f"Catalogue field {field_name} differs from the approved Costruct value")


def _price_seed_by_key() -> dict[str, dict[str, Any]]:
    return {price_seed_key(row): dict(row) for row in PRICE_SEEDS}


def _validate_price_rows(prices: list[dict[str, Any]], *, strict: bool) -> None:
    seeds = _price_seed_by_key()
    selections: list[tuple[str, str]] = []
    price_ids: list[tuple[str, str]] = []
    for row in prices:
        mode = row.get("mode")
        if mode not in {"live", "test"}:
            raise BootstrapError("Every subscription price requires a valid Stripe mode")
        if row.get("plan_key") not in {"pro", "team"}:
            raise BootstrapError("Subscription prices may only sell Individual or Team")
        if row.get("deployment_type") not in DEPLOYMENT_TYPES:
            raise BootstrapError("Every subscription price requires a hosted or self-hosted deployment")
        if row.get("billing_cycle") not in BILLING_CYCLES:
            raise BootstrapError("Every subscription price requires a monthly or yearly billing cycle")
        if str(row.get("currency") or "").lower() != "usd":
            raise BootstrapError("Subscription prices must be in USD")
        if row.get("pricing_unit") not in {"workspace", "editor"}:
            raise BootstrapError("Every subscription price must be per workspace or per editor")
        try:
            amount = Decimal(str(row.get("amount_usd")))
        except Exception as exc:
            raise BootstrapError("Subscription price amount is invalid") from exc
        if amount <= 0:
            raise BootstrapError("Subscription prices must be positive; Enterprise is never a checkout price")
        key = price_seed_key(row)
        selections.append((str(mode), key))
        price_id = str(row.get("stripe_price_id") or "").strip()
        product_id = str(row.get("stripe_product_id") or "").strip()
        if price_id:
            price_ids.append((str(mode), price_id))
        version = row.get("catalog_version")
        if version == CURRENT_PRICE_CATALOG_VERSION and key not in seeds and row.get("plan_key") in RETIRED_PLAN_KEYS:
            # Retired from sale (Individual): kept hidden so earlier
            # subscriptions keep reconciling.
            if row.get("is_public") is not False:
                raise BootstrapError(f"Retired subscription price {key}/{mode} must not be offered")
        elif version == CURRENT_PRICE_CATALOG_VERSION:
            seed = seeds.get(key)
            if seed is None or amount != seed["amount_usd"] or row.get("pricing_unit") != seed["pricing_unit"]:
                raise BootstrapError(f"Subscription price {key}/{mode} differs from the approved catalogue")
            if row.get("is_public") is not True:
                raise BootstrapError(f"Current subscription price {key}/{mode} must be public")
            if strict and (not price_id or not product_id):
                raise BootstrapError(f"Current subscription price {key}/{mode} is missing its Stripe identifiers")
        elif version == LEGACY_PRICE_CATALOG_VERSION:
            if (
                row.get("deployment_type") != "hosted" or row.get("plan_key") not in {"pro", "team"}
                or row.get("pricing_unit") != "workspace"
            ):
                raise BootstrapError("Legacy prices can only be flat hosted Pro or Team prices")
            if row.get("is_public") is not False:
                raise BootstrapError("Legacy prices must not be offered to new customers")
            if not price_id:
                raise BootstrapError(f"Legacy subscription price {key}/{mode} is missing its Stripe price ID")
        else:
            raise BootstrapError(f"Unknown subscription price catalogue version: {version}")
    if len(selections) != len(set(selections)):
        raise BootstrapError("Billing catalogue contains duplicate subscription prices")
    if len(price_ids) != len(set(price_ids)):
        raise BootstrapError("Billing catalogue reuses a Stripe price ID")
    if strict:
        expected = {(mode, key) for mode in ("live", "test") for key in seeds}
        current = {
            item for item in selections
            if item[1].startswith(f"{CURRENT_PRICE_CATALOG_VERSION}/") and item[1] in seeds
        }
        if current != expected:
            raise BootstrapError(
                "Billing catalogue must contain every current hosted and self-hosted price in both modes"
            )


def validate_catalog_payload(payload: dict[str, Any], *, strict: bool) -> None:
    if payload.get("format") != CATALOG_FORMAT:
        raise BootstrapError("Unsupported billing catalogue format")
    tiers = payload.get("subscription_tiers")
    prices = payload.get("subscription_prices")
    packs = payload.get("credit_packs")
    pricing = payload.get("ai_model_pricing", [])
    if (
        not isinstance(tiers, list) or not isinstance(prices, list)
        or not isinstance(packs, list) or not isinstance(pricing, list)
    ):
        raise BootstrapError("Billing catalogue collections must be arrays")
    if any(not isinstance(row, dict) for row in [*tiers, *prices, *packs, *pricing]):
        raise BootstrapError("Every billing catalogue row must be a JSON object")

    tier_keys = [(str(row.get("mode")), str(row.get("ref_name"))) for row in tiers]
    pack_keys = [(str(row.get("mode")), str(row.get("name"))) for row in packs]
    expected_tiers = {(mode, ref) for mode in ("live", "test") for ref in _seed_by_ref()}
    expected_packs = {(mode, name) for mode in ("live", "test") for name in _pack_seed_by_name()}
    if len(tier_keys) != len(set(tier_keys)) or len(pack_keys) != len(set(pack_keys)):
        raise BootstrapError("Billing catalogue contains duplicate tier or credit-pack keys")
    if strict and set(tier_keys) != expected_tiers:
        raise BootstrapError("Billing catalogue must contain exactly the four approved plans in both modes")
    if strict and set(pack_keys) != expected_packs:
        raise BootstrapError("Billing catalogue must contain exactly the four approved credit packs in both modes")
    if any("e2e" in name.lower() or "test pack" in name.lower() for _mode, name in pack_keys):
        raise BootstrapError("E2E/test-only credit packs cannot be imported")

    tier_seed = _seed_by_ref()
    for row in tiers:
        if not isinstance(row, dict) or row.get("mode") not in {"live", "test"}:
            raise BootstrapError("Every tier requires a valid Stripe mode")
        ref_name = str(row.get("ref_name") or "")
        if ref_name not in tier_seed:
            raise BootstrapError(f"Unknown subscription tier: {ref_name}")
        seed = tier_seed[ref_name]
        for field_name in (
            "name", "duration_months", "max_users", "max_historical_model_count",
            "max_historical_time_period", "price_monthly_usd", "price_yearly_usd",
            "max_projects", "max_viewers_per_project", "included_editor_seats",
            "per_seat_price_monthly_usd", "sort_order",
        ):
            _require_exact_number(row, field_name, seed[field_name])
        for field_name in ("stripe_monthly_price_id", "stripe_yearly_price_id", "stripe_per_seat_price_id"):
            if str(row.get(field_name) or "").strip():
                raise BootstrapError(
                    f"Tier {ref_name}/{row['mode']} carries a Stripe price; v2 prices belong in subscription_prices"
                )

    _validate_price_rows(prices, strict=strict)

    pack_seed = _pack_seed_by_name()
    for row in packs:
        if not isinstance(row, dict) or row.get("mode") not in {"live", "test"}:
            raise BootstrapError("Every credit pack requires a valid Stripe mode")
        name = str(row.get("name") or "")
        if name not in pack_seed:
            raise BootstrapError(f"Unknown credit pack: {name}")
        seed = pack_seed[name]
        for field_name in ("credit_amount_usd", "price_usd", "sort_order"):
            _require_exact_number(row, field_name, seed[field_name])
        if strict and (row.get("is_active") is not True or not str(row.get("stripe_price_id") or "").strip()):
            raise BootstrapError(f"Credit pack {name}/{row['mode']} is inactive or missing its Stripe price")


class StripeReader(Protocol):
    async def retrieve_price(self, price_id: str) -> dict[str, Any]: ...
    async def retrieve_product(self, product_id: str) -> dict[str, Any]: ...
    async def retrieve_subscription(self, subscription_id: str) -> dict[str, Any]: ...


class LiveStripeReader:
    def __init__(self, secret_key: str):
        self._client = stripe.StripeClient(secret_key)

    async def retrieve_price(self, price_id: str) -> dict[str, Any]:
        try:
            return as_dict(await self._client.v1.prices.retrieve_async(price_id))
        except stripe.StripeError as exc:
            raise BootstrapError(f"Stripe price {price_id} could not be retrieved") from exc

    async def retrieve_product(self, product_id: str) -> dict[str, Any]:
        try:
            return as_dict(await self._client.v1.products.retrieve_async(product_id))
        except stripe.StripeError as exc:
            raise BootstrapError(f"Stripe product {product_id} could not be retrieved") from exc

    async def retrieve_subscription(self, subscription_id: str) -> dict[str, Any]:
        try:
            return as_dict(await self._client.v1.subscriptions.retrieve_async(subscription_id))
        except stripe.StripeError as exc:
            raise BootstrapError(
                f"Stripe subscription {subscription_id} could not be retrieved"
            ) from exc


def _stripe_amount(price: dict[str, Any]) -> Decimal:
    raw = price.get("unit_amount_decimal")
    if raw in {None, ""}:
        raw = price.get("unit_amount")
    if raw in {None, ""}:
        raise BootstrapError("Stripe price has no fixed unit amount")
    return Decimal(str(raw)) / Decimal("100")


async def validate_catalog_with_stripe(
    payload: dict[str, Any],
    reader: StripeReader,
    *,
    mode: str = "live",
) -> None:
    """Validate IDs and amounts against Stripe without creating anything."""
    if mode not in {"live", "test"}:
        raise BootstrapError("Stripe validation mode must be live or test")
    livemode = mode == "live"
    checked_products: set[str] = set()

    async def check_product(
        product_id: str,
        *,
        require_active: bool = True,
        metadata: dict[str, str] | None = None,
    ) -> None:
        if not product_id or (product_id in checked_products and metadata is None):
            return
        product = await reader.retrieve_product(product_id)
        if str(product.get("id") or "") != product_id:
            raise BootstrapError(f"Stripe product {product_id} does not exist")
        if require_active and not bool(product.get("active")):
            raise BootstrapError(f"Stripe product {product_id} does not exist or is inactive")
        if bool(product.get("livemode")) != livemode:
            raise BootstrapError(f"Stripe product {product_id} belongs to the wrong mode")
        if metadata is not None:
            actual_metadata = as_dict(product.get("metadata"))
            for key, expected in metadata.items():
                if str(actual_metadata.get(key) or "") != expected:
                    raise BootstrapError(f"Stripe product {product_id} has the wrong {key} metadata")
        checked_products.add(product_id)

    async def check_price(
        price_id: str,
        *,
        amount: Decimal,
        interval: str | None,
        product_id: str,
        require_active: bool = True,
        metadata: dict[str, str] | None = None,
    ) -> None:
        price = await reader.retrieve_price(price_id)
        if str(price.get("id") or "") != price_id:
            raise BootstrapError(f"Stripe price {price_id} does not exist")
        # Archived legacy prices must keep reconciling existing subscriptions.
        if require_active and not bool(price.get("active")):
            raise BootstrapError(f"Stripe price {price_id} does not exist or is inactive")
        if metadata is not None:
            actual_metadata = as_dict(price.get("metadata"))
            for key, expected in metadata.items():
                if str(actual_metadata.get(key) or "") != expected:
                    raise BootstrapError(f"Stripe price {price_id} has the wrong {key} metadata")
        if bool(price.get("livemode")) != livemode or str(price.get("currency") or "").lower() != "usd":
            raise BootstrapError(f"Stripe price {price_id} has the wrong mode or currency")
        if _stripe_amount(price) != amount:
            raise BootstrapError(f"Stripe price {price_id} has the wrong amount")
        recurring = as_dict(price.get("recurring"))
        actual_interval = str(recurring.get("interval") or "") or None
        if actual_interval != interval:
            raise BootstrapError(f"Stripe price {price_id} has the wrong billing interval")
        actual_product = stripe_id(price.get("product")) or ""
        if product_id and actual_product != product_id:
            raise BootstrapError(f"Stripe price {price_id} belongs to an unexpected product")
        await check_product(
            product_id or actual_product,
            require_active=require_active,
            metadata=(
                {key: metadata[key] for key in ("plan_key", "deployment_type")} if metadata else None
            ),
        )

    for row in payload["subscription_prices"]:
        if row["mode"] != mode:
            continue
        current = row["catalog_version"] == CURRENT_PRICE_CATALOG_VERSION
        await check_price(
            str(row["stripe_price_id"]),
            amount=Decimal(str(row["amount_usd"])),
            interval=STRIPE_INTERVALS[str(row["billing_cycle"])],
            product_id=str(row.get("stripe_product_id") or ""),
            # Retired prices (hidden from sale) may be archived in Stripe.
            require_active=current and row.get("is_public") is True,
            metadata={field: str(row[field]) for field in CURRENT_PRICE_METADATA_FIELDS} if current else None,
        )
    for row in payload["credit_packs"]:
        if row["mode"] != mode:
            continue
        await check_price(
            str(row["stripe_price_id"]),
            amount=Decimal(str(row["price_usd"])),
            interval=None,
            product_id=str(row.get("stripe_product_id") or ""),
        )


async def apply_catalog(session: AsyncSession, payload: dict[str, Any]) -> None:
    validate_catalog_payload(payload, strict=True)
    for mode in ("test", "live"):
        await ensure_billing_catalog(session, mode)
    for row in payload["subscription_tiers"]:
        item = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.ref_name == row["ref_name"],
            SubscriptionTier.mode == row["mode"],
        ))
        if item is None:
            raise BootstrapError("Approved subscription tier could not be created")
        for field_name in (
            "name", "duration_months", "max_users", "max_historical_model_count",
            "max_historical_time_period", "max_projects", "max_viewers_per_project",
            "included_editor_seats", "stripe_product_id", "stripe_monthly_price_id",
            "stripe_yearly_price_id", "stripe_per_seat_price_id", "is_public", "sort_order",
        ):
            setattr(item, field_name, row[field_name])
        for field_name in ("price_monthly_usd", "price_yearly_usd", "per_seat_price_monthly_usd"):
            value = row[field_name]
            setattr(item, field_name, None if value is None else Decimal(str(value)))
    for row in payload["subscription_prices"]:
        await _apply_price_row(session, row)
    for row in payload["credit_packs"]:
        item = await session.scalar(select(CreditPack).where(
            CreditPack.name == row["name"],
            CreditPack.mode == row["mode"],
        ))
        if item is None:
            raise BootstrapError("Approved credit pack could not be created")
        item.credit_amount_usd = Decimal(str(row["credit_amount_usd"]))
        item.price_usd = Decimal(str(row["price_usd"]))
        for field_name in ("sort_order", "is_active", "stripe_product_id", "stripe_price_id"):
            setattr(item, field_name, row[field_name])
    await session.flush()


async def _apply_price_row(session: AsyncSession, row: dict[str, Any]) -> None:
    """Attach Stripe IDs to one price row without ever repurposing a price.

    Stripe price amounts are immutable, so an existing row's Price ID, amount,
    and product can only be filled in, never replaced.
    """
    key = price_seed_key(row)
    item = await session.scalar(select(SubscriptionPrice).where(
        SubscriptionPrice.mode == row["mode"],
        SubscriptionPrice.catalog_version == row["catalog_version"],
        SubscriptionPrice.plan_key == row["plan_key"],
        SubscriptionPrice.deployment_type == row["deployment_type"],
        SubscriptionPrice.billing_cycle == row["billing_cycle"],
    ))
    amount = Decimal(str(row["amount_usd"]))
    price_id = str(row.get("stripe_price_id") or "").strip()
    product_id = str(row.get("stripe_product_id") or "").strip()
    if item is None:
        item = SubscriptionPrice(
            id=uuid5(NAMESPACE_URL, f"https://co-struct.ai/subscription-price/{row['mode']}/{key}"),
            mode=row["mode"],
            catalog_version=row["catalog_version"],
            plan_key=row["plan_key"],
            deployment_type=row["deployment_type"],
            billing_cycle=row["billing_cycle"],
            amount_usd=amount,
            pricing_unit=row["pricing_unit"],
            currency="usd",
            stripe_product_id="",
            stripe_price_id="",
            is_public=bool(row["is_public"]),
        )
        session.add(item)
    if item.amount_usd != amount or item.pricing_unit != row["pricing_unit"]:
        raise BootstrapError(f"Subscription price {key}/{row['mode']} amount or pricing unit cannot change")
    if item.stripe_price_id and price_id and item.stripe_price_id != price_id:
        raise BootstrapError(f"Subscription price {key}/{row['mode']} already has a different Stripe price")
    if item.stripe_product_id and product_id and item.stripe_product_id != product_id:
        raise BootstrapError(f"Subscription price {key}/{row['mode']} already has a different Stripe product")
    item.stripe_price_id = item.stripe_price_id or price_id
    item.stripe_product_id = item.stripe_product_id or product_id
    item.is_public = bool(row["is_public"])


@dataclass
class LegacyUser:
    source_id: str
    email: str
    display_name: str
    is_active: bool
    email_verified_at: datetime
    google_subject: str
    google_email: str
    created_at: datetime
    is_platform_admin: bool = False


@dataclass
class LegacyTransaction:
    source_id: str
    source_user_id: str | None
    transaction_type: str
    amount: Decimal
    balance_after: Decimal
    description: str
    reference_id: str
    metadata_values: dict[str, Any]
    created_at: datetime


@dataclass
class LegacyBoundary:
    source_party_id: str
    name: str
    source_subscription_id: str
    plan_key: str
    billing_cycle: str
    status: str
    stripe_customer_id: str
    stripe_subscription_id: str
    source_user_ids: set[str]
    balance: Decimal
    reserved: Decimal
    lifetime_purchased: Decimal
    lifetime_consumed: Decimal
    balance_created_at: datetime
    transactions: list[LegacyTransaction] = field(default_factory=list)
    cancel_at_period_end: bool = False
    current_period_end: datetime | None = None


@dataclass
class BillingShellSnapshot:
    users: dict[str, LegacyUser]
    boundaries: list[LegacyBoundary]


REQUIRED_LEGACY_TABLES = {
    "auth_user",
    "account_emailaddress",
    "socialaccount_socialaccount",
    "costruct_party",
    "costruct_partyindividual",
    "costruct_partyorganisation",
    "costruct_partyorganisationmember",
    "costruct_partyorganisationmember_org_roles",
    "costruct_organisationrole",
    "costruct_subscriptiontier",
    "costruct_subscription",
    "costruct_creditbalance",
    "costruct_credittransaction",
    "costruct_creditreservation",
}


def _sync_database_url(raw_url: str) -> URL:
    url = make_url(raw_url)
    if url.drivername in {"postgres", "postgresql", "postgresql+asyncpg"}:
        return url.set(drivername="postgresql+psycopg")
    if url.drivername == "sqlite+aiosqlite":
        return url.set(drivername="sqlite")
    return url


def _database_identity(raw_url: str) -> tuple[str | None, int | None, str | None]:
    url = make_url(raw_url)
    return url.host, url.port, url.database


def _one(connection: Connection, statement: str, **parameters: Any) -> dict[str, Any]:
    rows = [dict(row) for row in connection.execute(text(statement), parameters).mappings()]
    if len(rows) != 1:
        raise BootstrapError("Original database does not contain exactly one required source row")
    return rows[0]


def _source_users_for_boundary(connection: Connection, party: dict[str, Any]) -> tuple[set[str], set[str]]:
    user_ids: set[str] = set()
    platform_admin_ids: set[str] = set()
    if party["kind"] == "individual":
        individual = _one(
            connection,
            "SELECT user_id FROM costruct_partyindividual WHERE party_id = :party_id",
            party_id=party["party_id"],
        )
        if individual["user_id"] is None:
            raise BootstrapError("Paid individual boundary has no linked user")
        user_ids.add(str(individual["user_id"]))
        return user_ids, platform_admin_ids
    if party["kind"] != "organisation":
        raise BootstrapError("Paid subscription belongs to an unsupported party kind")

    organisation = _one(
        connection,
        "SELECT id FROM costruct_partyorganisation WHERE party_id = :party_id",
        party_id=party["party_id"],
    )
    memberships = list(connection.execute(text("""
        SELECT m.id, COALESCE(m.user_id, i.user_id) AS resolved_user_id
        FROM costruct_partyorganisationmember AS m
        LEFT JOIN costruct_partyindividual AS i ON i.id = m.individual_id
        WHERE m.organisation_id = :organisation_id
        ORDER BY m.id
    """), {"organisation_id": organisation["id"]}).mappings())
    for membership in memberships:
        if membership["resolved_user_id"] is None:
            continue
        user_id = str(membership["resolved_user_id"])
        user_ids.add(user_id)
        roles = connection.execute(text("""
            SELECT r.ref_name, r.name
            FROM costruct_partyorganisationmember_org_roles AS link
            JOIN costruct_organisationrole AS r ON r.id = link.organisationrole_id
            WHERE link.partyorganisationmember_id = :membership_id
        """), {"membership_id": membership["id"]}).mappings()
        normalized = {
            str(role["ref_name"] or role["name"] or "").strip().lower().replace(" ", "_")
            for role in roles
        }
        if "platform_super_admin" in normalized:
            platform_admin_ids.add(user_id)
    if not user_ids:
        raise BootstrapError("Paid organisation boundary has no linked member")
    return user_ids, platform_admin_ids


def _load_legacy_user(connection: Connection, user_id: str, *, platform_admin: bool) -> LegacyUser:
    user = _one(connection, """
        SELECT id, email, first_name, last_name, username, is_active, date_joined
        FROM auth_user WHERE id = :user_id
    """, user_id=user_id)
    email = str(user["email"] or "").strip().lower()
    if not email:
        raise BootstrapError("Paid source user has no email address")
    verified = _one(connection, """
        SELECT email, verified
        FROM account_emailaddress
        WHERE user_id = :user_id AND LOWER(email) = :email
        ORDER BY "primary" DESC, id
    """, user_id=user_id, email=email)
    if not verified["verified"]:
        raise BootstrapError("Paid source user's email is not verified")
    social = _one(connection, """
        SELECT uid, provider
        FROM socialaccount_socialaccount
        WHERE user_id = :user_id AND provider = 'google'
        ORDER BY id
    """, user_id=user_id)
    display_name = " ".join(
        part.strip() for part in (str(user["first_name"] or ""), str(user["last_name"] or "")) if part.strip()
    ) or str(user["username"] or "").strip() or email.split("@", 1)[0]
    verified_at = _aware(user["date_joined"]) or datetime.now(timezone.utc)
    return LegacyUser(
        source_id=str(user["id"]),
        email=email,
        display_name=display_name,
        is_active=bool(user["is_active"]),
        email_verified_at=verified_at,
        google_subject=str(social["uid"]),
        google_email=str(verified["email"]).strip().lower(),
        created_at=verified_at,
        is_platform_admin=platform_admin,
    )


def _load_boundary_credits(connection: Connection, boundary: LegacyBoundary) -> None:
    balance = _one(connection, """
        SELECT balance, reserved, lifetime_purchased, lifetime_consumed, created_at
        FROM costruct_creditbalance WHERE party_id = :party_id
    """, party_id=boundary.source_party_id)
    boundary.balance = _decimal(balance["balance"])
    boundary.reserved = _decimal(balance["reserved"])
    boundary.lifetime_purchased = _decimal(balance["lifetime_purchased"])
    boundary.lifetime_consumed = _decimal(balance["lifetime_consumed"])
    boundary.balance_created_at = _aware(balance["created_at"]) or datetime.now(timezone.utc)
    if boundary.reserved != 0:
        raise BootstrapError("A paid source boundary has reserved AI credit; cutover cannot continue")
    active_reservations = connection.scalar(text("""
        SELECT COUNT(*) FROM costruct_creditreservation
        WHERE party_id = :party_id AND status = 'reserved'
    """), {"party_id": boundary.source_party_id})
    if int(active_reservations or 0) != 0:
        raise BootstrapError("A paid source boundary has active credit reservations")
    rows = connection.execute(text("""
        SELECT id, user_id, transaction_type, amount, balance_after, description,
               reference_id, metadata, created_at
        FROM costruct_credittransaction
        WHERE party_id = :party_id
        ORDER BY created_at, id
    """), {"party_id": boundary.source_party_id}).mappings()
    boundary.transactions = [LegacyTransaction(
        source_id=str(row["id"]),
        source_user_id=str(row["user_id"]) if row["user_id"] is not None else None,
        transaction_type=str(row["transaction_type"]),
        amount=_decimal(row["amount"]),
        balance_after=_decimal(row["balance_after"]),
        description=str(row["description"] or ""),
        reference_id=str(row["reference_id"] or ""),
        metadata_values=_json_object(row["metadata"]),
        created_at=_aware(row["created_at"]) or boundary.balance_created_at,
    ) for row in rows]
    unsupported = {row.transaction_type for row in boundary.transactions} - SUPPORTED_TRANSACTION_TYPES
    if unsupported:
        raise BootstrapError(f"Legacy ledger contains unsupported transaction types: {sorted(unsupported)}")


def _validate_snapshot(snapshot: BillingShellSnapshot, *, strict: bool) -> None:
    if not snapshot.boundaries:
        raise BootstrapError("No live Stripe-linked billing shells were found")
    referenced_users = set().union(*(boundary.source_user_ids for boundary in snapshot.boundaries))
    if referenced_users != set(snapshot.users):
        raise BootstrapError("Billing boundaries and imported user set do not match")
    transaction_users = {
        row.source_user_id
        for boundary in snapshot.boundaries
        for row in boundary.transactions
        if row.source_user_id is not None
    }
    if not transaction_users.issubset(referenced_users):
        raise BootstrapError("Legacy ledger references a user outside the approved billing shell")
    if sum(1 for user in snapshot.users.values() if user.is_platform_admin) != 1:
        raise BootstrapError("Exactly one explicit legacy platform super administrator is required")
    if len({boundary.stripe_subscription_id for boundary in snapshot.boundaries}) != len(snapshot.boundaries):
        raise BootstrapError("Source billing shells contain duplicate Stripe subscription IDs")
    if len({boundary.stripe_customer_id for boundary in snapshot.boundaries}) != len(snapshot.boundaries):
        raise BootstrapError("Source billing shells contain duplicate Stripe customer IDs")
    if strict:
        counts = Counter(
            row.transaction_type for boundary in snapshot.boundaries for row in boundary.transactions
        )
        if len(snapshot.users) != 1 or len(snapshot.boundaries) != 2:
            raise BootstrapError("Strict migration expects one user and two paid billing boundaries")
        if counts != EXPECTED_TRANSACTION_COUNTS:
            raise BootstrapError("Strict migration source ledger counts differ from the approved snapshot")
        if sum((row.balance for row in snapshot.boundaries), Decimal("0")) != EXPECTED_BALANCE:
            raise BootstrapError("Strict migration source balance differs from the approved snapshot")
        if sum((row.lifetime_purchased for row in snapshot.boundaries), Decimal("0")) != EXPECTED_PURCHASED:
            raise BootstrapError("Strict migration purchased total differs from the approved snapshot")
        if sum((row.lifetime_consumed for row in snapshot.boundaries), Decimal("0")) != EXPECTED_CONSUMED:
            raise BootstrapError("Strict migration consumed total differs from the approved snapshot")


def load_billing_shell_snapshot(
    source_database_url: str,
    *,
    target_database_url: str,
    strict: bool,
) -> BillingShellSnapshot:
    if _database_identity(source_database_url) == _database_identity(target_database_url):
        raise BootstrapError("Source and target database identities must be different")
    engine = create_engine(_sync_database_url(source_database_url), pool_pre_ping=True)
    try:
        available = set(inspect(engine).get_table_names())
        missing = REQUIRED_LEGACY_TABLES - available
        if missing:
            raise BootstrapError(f"Original database is missing required tables: {', '.join(sorted(missing))}")
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                if connection.dialect.name == "postgresql":
                    connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                subscription_rows = list(connection.execute(text("""
                    SELECT s.id AS subscription_id, s.party_id, s.stripe_subscription_id,
                           s.stripe_customer_id, s.billing_cycle, s.status,
                           t.ref_name AS plan_key, p.display_name, p.kind
                    FROM costruct_subscription AS s
                    JOIN costruct_subscriptiontier AS t ON t.id = s.subscription_tier_id
                    JOIN costruct_party AS p ON p.id = s.party_id
                    WHERE s.is_active = TRUE
                      AND t.mode = 'live'
                      AND t.ref_name IN ('pro', 'team')
                      AND COALESCE(s.stripe_subscription_id, '') <> ''
                      AND COALESCE(s.stripe_customer_id, '') <> ''
                    ORDER BY s.id
                """)).mappings())
                users_to_admin: dict[str, bool] = {}
                boundaries: list[LegacyBoundary] = []
                for row in subscription_rows:
                    source_user_ids, admin_ids = _source_users_for_boundary(connection, dict(row))
                    for user_id in source_user_ids:
                        users_to_admin[user_id] = users_to_admin.get(user_id, False) or user_id in admin_ids
                    boundary = LegacyBoundary(
                        source_party_id=str(row["party_id"]),
                        name=str(row["display_name"] or "Costruct workspace"),
                        source_subscription_id=str(row["subscription_id"]),
                        plan_key=str(row["plan_key"]),
                        billing_cycle=str(row["billing_cycle"]),
                        status="canceled" if str(row["status"]) == "cancelled" else str(row["status"]),
                        stripe_customer_id=str(row["stripe_customer_id"]),
                        stripe_subscription_id=str(row["stripe_subscription_id"]),
                        source_user_ids=source_user_ids,
                        balance=Decimal("0"),
                        reserved=Decimal("0"),
                        lifetime_purchased=Decimal("0"),
                        lifetime_consumed=Decimal("0"),
                        balance_created_at=datetime.now(timezone.utc),
                    )
                    _load_boundary_credits(connection, boundary)
                    boundaries.append(boundary)
                users = {
                    user_id: _load_legacy_user(connection, user_id, platform_admin=is_admin)
                    for user_id, is_admin in users_to_admin.items()
                }
                snapshot = BillingShellSnapshot(users=users, boundaries=boundaries)
                _validate_snapshot(snapshot, strict=strict)
                return snapshot
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def _live_price_map(payload: dict[str, Any]) -> dict[str, tuple[str, str]]:
    # Original billing shells were all Costruct-hosted Pro/Team subscriptions.
    result: dict[str, tuple[str, str]] = {}
    for row in payload["subscription_prices"]:
        if row["mode"] != "live" or row["deployment_type"] != "hosted" or not row.get("stripe_price_id"):
            continue
        result[str(row["stripe_price_id"])] = (str(row["plan_key"]), str(row["billing_cycle"]))
    return result


async def reconcile_snapshot_with_stripe(
    snapshot: BillingShellSnapshot,
    payload: dict[str, Any],
    reader: StripeReader,
) -> None:
    price_map = _live_price_map(payload)
    for boundary in snapshot.boundaries:
        current = await reader.retrieve_subscription(boundary.stripe_subscription_id)
        if str(current.get("id") or "") != boundary.stripe_subscription_id:
            raise BootstrapError("Stripe returned a different subscription identity")
        if not bool(current.get("livemode")):
            raise BootstrapError("A source billing shell does not refer to a live-mode Stripe subscription")
        customer_id = stripe_id(current.get("customer")) or ""
        if customer_id != boundary.stripe_customer_id:
            raise BootstrapError("Stripe customer identity differs from the original billing shell")
        matches: list[tuple[str, str, str, datetime | None]] = []
        for item_value in as_dict(current.get("items")).get("data", []):
            item = as_dict(item_value)
            price_id = stripe_id(item.get("price")) or ""
            if price_id not in price_map:
                continue
            period_raw = item.get("current_period_end") or current.get("current_period_end")
            period_end = datetime.fromtimestamp(int(period_raw), timezone.utc) if period_raw else None
            plan_key, cycle = price_map[price_id]
            matches.append((plan_key, cycle, price_id, period_end))
        if len(matches) != 1:
            raise BootstrapError("Stripe subscription must contain exactly one approved base-tier price")
        boundary.plan_key, boundary.billing_cycle, _price_id, boundary.current_period_end = matches[0]
        boundary.status = str(current.get("status") or "unknown")
        boundary.cancel_at_period_end = bool(current.get("cancel_at_period_end"))


def _assert_existing(existing: Any, expected: dict[str, Any], label: str) -> None:
    for field_name, expected_value in expected.items():
        actual = getattr(existing, field_name)
        if isinstance(actual, Decimal):
            matches = actual == Decimal(str(expected_value))
        elif isinstance(actual, datetime) and isinstance(expected_value, datetime):
            matches = _aware(actual) == _aware(expected_value)
        else:
            matches = actual == expected_value
        if not matches:
            raise BootstrapError(f"Existing deterministic {label} conflicts on {field_name}")


async def apply_billing_shell(session: AsyncSession, snapshot: BillingShellSnapshot) -> None:
    _validate_snapshot(snapshot, strict=True)
    imported_user_ids = {source_id: stable_legacy_id("auth_user", source_id) for source_id in snapshot.users}
    admin_source_id = next(source_id for source_id, user in snapshot.users.items() if user.is_platform_admin)
    target_admin_id = imported_user_ids[admin_source_id]
    existing_admin_ids = set(await session.scalars(select(User.id).where(User.is_platform_admin.is_(True))))
    if existing_admin_ids and target_admin_id not in existing_admin_ids:
        raise BootstrapError("Target database does not include the expected platform administrator")

    for source_id, source in snapshot.users.items():
        target_id = imported_user_ids[source_id]
        email_owner = await session.scalar(select(User).where(User.email == source.email))
        if email_owner is not None and email_owner.id != target_id:
            raise BootstrapError("Target email is already owned by a different user")
        user = await session.get(User, target_id)
        expected = {
            "email": source.email,
            "display_name": source.display_name,
            "is_active": source.is_active,
            "is_platform_admin": source.is_platform_admin,
        }
        if user is None:
            user = User(
                id=target_id,
                password_hash=hash_password(secrets.token_urlsafe(64)),
                email_verified_at=source.email_verified_at,
                first_run_welcome_status="pending",
                canvas_tour_status="pending",
                created_at=source.created_at,
                updated_at=source.created_at,
                **expected,
            )
            session.add(user)
        else:
            _assert_existing(user, expected, "user")
        social_id = stable_legacy_id("socialaccount_socialaccount", f"google:{source.google_subject}")
        social = await session.get(SocialIdentity, social_id)
        social_expected = {
            "user_id": target_id,
            "provider": "google",
            "subject": source.google_subject,
            "email": source.google_email,
            "email_verified": True,
        }
        if social is None:
            subject_owner = await session.scalar(select(SocialIdentity).where(
                SocialIdentity.provider == "google",
                SocialIdentity.subject == source.google_subject,
            ))
            if subject_owner is not None:
                raise BootstrapError("Google subject is already linked to a different identity")
            session.add(SocialIdentity(id=social_id, **social_expected))
        else:
            _assert_existing(social, social_expected, "social identity")
    await session.flush()

    for boundary in snapshot.boundaries:
        organization_id = stable_legacy_id("costruct_party", boundary.source_party_id)
        membership_user_id = imported_user_ids[next(iter(boundary.source_user_ids))]
        effective_plan = boundary.plan_key if boundary.status in ENTITLED_STATUSES else "free"
        organization_expected = {
            "name": boundary.name,
            "plan_key": effective_plan,
            "plan_source": "stripe",
        }
        organization = await session.get(Organization, organization_id)
        if organization is None:
            organization = Organization(id=organization_id, **organization_expected)
            session.add(organization)
        else:
            _assert_existing(organization, organization_expected, "organization")
        membership_id = stable_legacy_id("organization_membership", f"{boundary.source_party_id}:{next(iter(boundary.source_user_ids))}")
        membership = await session.get(OrganizationMembership, membership_id)
        membership_expected = {
            "organization_id": organization_id,
            "user_id": membership_user_id,
            "role": "owner",
        }
        if membership is None:
            session.add(OrganizationMembership(id=membership_id, **membership_expected))
        else:
            _assert_existing(membership, membership_expected, "organization membership")

        price_column = "stripe_yearly_price_id" if boundary.billing_cycle == "yearly" else "stripe_monthly_price_id"
        tier = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.mode == "live",
            SubscriptionTier.ref_name == boundary.plan_key,
        ))
        if tier is None:
            raise BootstrapError("Stripe-reconciled tier is absent from the target catalogue")
        price_id = getattr(tier, price_column)
        subscription_id = stable_legacy_id("costruct_subscription", boundary.source_subscription_id)
        subscription_expected = {
            "organization_id": organization_id,
            "mode": "live",
            "plan_key": boundary.plan_key,
            "billing_cycle": boundary.billing_cycle,
            "status": boundary.status,
            "stripe_customer_id": boundary.stripe_customer_id,
            "stripe_subscription_id": boundary.stripe_subscription_id,
            "stripe_price_id": price_id,
            "cancel_at_period_end": boundary.cancel_at_period_end,
            "current_period_end": boundary.current_period_end,
        }
        subscription = await session.get(OrganizationSubscription, subscription_id)
        if subscription is None:
            conflicting = await session.scalar(select(OrganizationSubscription).where(
                OrganizationSubscription.mode == "live",
                OrganizationSubscription.stripe_subscription_id == boundary.stripe_subscription_id,
            ))
            if conflicting is not None:
                raise BootstrapError("Stripe subscription is already attached to a different target row")
            session.add(OrganizationSubscription(
                id=subscription_id,
                last_synced_at=datetime.now(timezone.utc),
                **subscription_expected,
            ))
        else:
            _assert_existing(subscription, subscription_expected, "organization subscription")

        balance_id = stable_legacy_id("costruct_creditbalance", boundary.source_party_id)
        balance_expected = {
            "organization_id": organization_id,
            "balance": boundary.balance,
            "reserved": boundary.reserved,
            "lifetime_purchased": boundary.lifetime_purchased,
            "lifetime_consumed": boundary.lifetime_consumed,
        }
        balance = await session.get(CreditBalance, balance_id)
        if balance is None:
            existing_balance = await session.scalar(select(CreditBalance).where(
                CreditBalance.organization_id == organization_id,
            ))
            if existing_balance is not None:
                raise BootstrapError("Target organisation already has a non-deterministic credit balance")
            session.add(CreditBalance(
                id=balance_id,
                created_at=boundary.balance_created_at,
                updated_at=boundary.balance_created_at,
                **balance_expected,
            ))
        else:
            _assert_existing(balance, balance_expected, "credit balance")

        opening = boundary.balance - sum((row.amount for row in boundary.transactions), Decimal("0"))
        if opening != 0:
            opening_id = stable_legacy_id("migration_opening_credit", boundary.source_party_id)
            opening_time = min(
                (row.created_at for row in boundary.transactions),
                default=boundary.balance_created_at,
            ) - timedelta(microseconds=1)
            opening_expected = {
                "organization_id": organization_id,
                "user_id": membership_user_id,
                "transaction_type": "promotional_credit",
                "amount": opening,
                "balance_after": opening,
                "description": "Legacy opening balance reconciliation",
                "reference_id": f"legacy-opening:{boundary.source_party_id}",
            }
            existing_opening = await session.get(CreditTransaction, opening_id)
            if existing_opening is None:
                session.add(CreditTransaction(
                    id=opening_id,
                    created_at=opening_time,
                    metadata_values={
                        "migration": "costruct1_billing_shell",
                        "reason": "source balance exceeded the immutable source ledger total",
                        "source_party_id": boundary.source_party_id,
                    },
                    **opening_expected,
                ))
            else:
                _assert_existing(existing_opening, opening_expected, "opening credit transaction")
        for row in boundary.transactions:
            transaction_id = stable_legacy_id("costruct_credittransaction", row.source_id)
            expected = {
                "organization_id": organization_id,
                "user_id": imported_user_ids[row.source_user_id] if row.source_user_id else None,
                "transaction_type": row.transaction_type,
                "amount": row.amount,
                "balance_after": row.balance_after,
                "description": row.description,
                "reference_id": row.reference_id,
            }
            existing_transaction = await session.get(CreditTransaction, transaction_id)
            if existing_transaction is None:
                metadata = dict(row.metadata_values)
                metadata["legacy_source_id"] = row.source_id
                metadata["migration"] = "costruct1_billing_shell"
                session.add(CreditTransaction(
                    id=transaction_id,
                    metadata_values=metadata,
                    created_at=row.created_at,
                    **expected,
                ))
            else:
                _assert_existing(existing_transaction, expected, "credit transaction")
    await session.flush()


async def bootstrap(
    *,
    catalog: dict[str, Any],
    snapshot: BillingShellSnapshot | None,
    model_name: str,
    reader: StripeReader | None,
    validate_stripe: bool,
    apply: bool,
) -> dict[str, Any]:
    if validate_stripe:
        if reader is None:
            raise BootstrapError("Stripe validation was requested without a live Stripe reader")
        await validate_catalog_with_stripe(catalog, reader, mode="live")
        if snapshot is not None:
            await reconcile_snapshot_with_stripe(snapshot, catalog, reader)
    elif apply:
        raise BootstrapError("Applying production bootstrap requires live Stripe validation")
    async with SessionLocal() as session:
        try:
            await apply_catalog(session, catalog)
            platform_ai = await ensure_platform_ai_configuration(
                session,
                model_name=model_name,
                reasoning_effort=settings.openai_reasoning_effort,
                strict=True,
            )
            try:
                await ensure_openai_provider_configuration(
                    session,
                    encrypted_api_key=(
                        settings.openai_api_key_encrypted.get_secret_value()
                        if settings.openai_api_key_encrypted else ""
                    ),
                    plaintext_api_key=(
                        settings.openai_api_key.get_secret_value()
                        if settings.openai_api_key else ""
                    ),
                    model_name=platform_ai.model_name,
                    support_model_name=platform_ai.support_model_name,
                )
                await ensure_default_intent_router_override(session)
            except (ValueError, AIProviderCredentialError) as error:
                if apply:
                    raise BootstrapError(str(error)) from error
            if snapshot is not None:
                await apply_billing_shell(session, snapshot)
            if apply:
                await session.commit()
            else:
                await session.rollback()
        except Exception:
            await session.rollback()
            raise
    return {
        "mode": "applied" if apply else "dry-run",
        "launch": "fresh" if snapshot is None else "billing-shell-migration",
        "users": len(snapshot.users) if snapshot is not None else 0,
        "organizations": len(snapshot.boundaries) if snapshot is not None else 0,
        "subscriptions": len(snapshot.boundaries) if snapshot is not None else 0,
        "credit_transactions": 0 if snapshot is None else sum(
            len(boundary.transactions) for boundary in snapshot.boundaries
        )
        + sum(
            boundary.balance - sum((row.amount for row in boundary.transactions), Decimal("0")) != 0
            for boundary in snapshot.boundaries if snapshot is not None
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument(
        "--catalog-sha256",
        default=os.environ.get("COSTRUCT_BILLING_CATALOG_SHA256", ""),
        help="Approved SHA-256 (prefer COSTRUCT_BILLING_CATALOG_SHA256)",
    )
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--validate-stripe", action="store_true")
    parser.add_argument(
        "--fresh-launch",
        action="store_true",
        help="Seed only the approved catalogue and platform AI policy; import no legacy accounts or billing shells",
    )
    parser.add_argument(
        "--source-database-url-env",
        default="COSTRUCT_SOURCE_DATABASE_URL",
        metavar="NAME",
        help="Read the source URL from this environment variable; never place the URL in argv",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", default="")
    return parser


async def _main_async(args: argparse.Namespace) -> None:
    if not args.strict:
        raise BootstrapError("Production bootstrap requires --strict")
    if args.apply and not args.validate_stripe:
        raise BootstrapError("Applying production bootstrap requires --validate-stripe")
    required_confirmation = FRESH_CONFIRMATION if args.fresh_launch else CONFIRMATION
    if args.apply and args.confirm != required_confirmation:
        raise BootstrapError(
            f"Applying production bootstrap requires --confirm {required_confirmation}"
        )
    if args.validate_stripe and (
        settings.stripe_mode != "live"
        or not settings.stripe_secret_key
        or not settings.stripe_secret_key.startswith("sk_live_")
    ):
        raise BootstrapError("Stripe validation requires a live-mode Stripe secret")
    catalog = load_verified_catalog(args.catalog, args.catalog_sha256)
    snapshot = None
    if not args.fresh_launch:
        source_url = os.environ.get(args.source_database_url_env, "")
        if not source_url:
            raise BootstrapError(
                f"Source database URL environment variable {args.source_database_url_env} is empty"
            )
        snapshot = await asyncio.to_thread(
            load_billing_shell_snapshot,
            source_url,
            target_database_url=settings.database_url,
            strict=True,
        )
    result = await bootstrap(
        catalog=catalog,
        snapshot=snapshot,
        model_name=settings.openai_model,
        reader=LiveStripeReader(settings.stripe_secret_key) if args.validate_stripe else None,
        validate_stripe=bool(args.validate_stripe),
        apply=bool(args.apply),
    )
    print(json.dumps(result, sort_keys=True))


def main() -> None:
    args = build_parser().parse_args()
    try:
        asyncio.run(_main_async(args))
    except BootstrapError as exc:
        raise SystemExit(f"Production bootstrap refused: {exc}") from exc


if __name__ == "__main__":
    main()
