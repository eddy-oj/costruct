from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import stripe
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from .billing_catalog_seed import LEGACY_PRICE_CATALOG_VERSION
from .config import settings
from .models import BillingWebhookEvent, CreditBalance, CreditCheckoutAttempt, CreditPack, CreditTransaction, Organization, OrganizationSubscription, SelfHostedLicence, SubscriptionPrice, SubscriptionTier

logger = logging.getLogger(__name__)
ENTITLED_STATUSES = {"active", "trialing", "past_due"}
# Only a settled paid period extends a self-hosted licence's update coverage;
# a past-due renewal keeps the licence active without covering unpaid time.
LICENCE_COVERAGE_STATUSES = {"active", "trialing"}
SUPPORTED_EVENTS = {
    "checkout.session.completed",
    "checkout.session.async_payment_succeeded",
    "checkout.session.async_payment_failed",
    "checkout.session.expired",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
}


class BillingReconciliationError(RuntimeError):
    pass


def as_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return dict(value or {})


def stripe_mode_is_live() -> bool:
    return settings.stripe_mode == "live"


def checkout_cart_fingerprint(**cart: Any) -> str:
    """Return a stable identity for the exact cart sent to Stripe."""

    encoded = json.dumps(cart, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def require_stripe_configuration() -> None:
    if not settings.stripe_enabled:
        raise HTTPException(status_code=503, detail={"code": "billing_not_configured"})
    require_stripe_api_configuration()


def require_stripe_api_configuration() -> None:
    if not settings.stripe_secret_key:
        raise HTTPException(status_code=503, detail={"code": "billing_not_configured"})
    expected_prefix = "sk_live_" if stripe_mode_is_live() else "sk_test_"
    if not settings.stripe_secret_key or not settings.stripe_secret_key.startswith(expected_prefix):
        raise HTTPException(status_code=503, detail={"code": "stripe_mode_mismatch"})


def client() -> stripe.StripeClient:
    require_stripe_api_configuration()
    return stripe.StripeClient(settings.stripe_secret_key or "")


async def create_checkout_session(
    *,
    organization: Organization,
    customer_email: str,
    customer_id: str | None,
    idempotency_key: str,
    price: SubscriptionPrice,
    seats: int = 1,
    credit_pack: CreditPack | None = None,
) -> dict[str, Any]:
    price_id = price.stripe_price_id
    if price.pricing_unit != "editor":
        seats = 1
    if not price_id:
        raise HTTPException(status_code=422, detail={"code": "tier_price_unavailable"})
    # Metadata is diagnostic only.  Reconciliation derives the plan and
    # deployment from the immutable Stripe Price ID recorded server-side.
    subscription_metadata = {
        "organization_id": str(organization.id),
        "plan_key": price.plan_key,
        "deployment_type": price.deployment_type,
        "billing_cycle": price.billing_cycle,
        "catalog_version": price.catalog_version,
        "pricing_unit": price.pricing_unit,
    }
    metadata = {"checkout_kind": "subscription", **subscription_metadata}
    line_items = [{"price": price_id, "quantity": seats}]
    if credit_pack:
        if not credit_pack.stripe_price_id:
            raise HTTPException(status_code=422, detail={"code": "credit_pack_price_unavailable"})
        metadata["credit_pack_id"] = str(credit_pack.id)
        line_items.append({"price": credit_pack.stripe_price_id, "quantity": 1})
    params: dict[str, Any] = {
        "mode": "subscription",
        "client_reference_id": str(organization.id),
        "line_items": line_items,
        "success_url": f"{settings.frontend_origin.rstrip('/')}/projects?billing=success&organization_id={organization.id}&session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{settings.frontend_origin.rstrip('/')}/projects?billing=cancelled&organization_id={organization.id}",
        "metadata": metadata,
        "subscription_data": {"metadata": subscription_metadata},
    }
    if credit_pack is None:
        params["allow_promotion_codes"] = True
    if customer_id:
        params["customer"] = customer_id
    else:
        params["customer_email"] = customer_email
    result = await client().v1.checkout.sessions.create_async(
        params,
        options={"idempotency_key": idempotency_key},
    )
    return as_dict(result)


async def create_credit_pack_checkout_session(
    *,
    organization: Organization,
    customer_email: str,
    customer_id: str | None,
    pack: CreditPack,
    checkout_attempt_id: UUID,
    idempotency_key: str,
) -> dict[str, Any]:
    if not pack.stripe_price_id:
        raise HTTPException(status_code=422, detail={"code": "credit_pack_price_unavailable"})
    metadata = {
        "checkout_kind": "credits",
        "organization_id": str(organization.id),
        "credit_pack_id": str(pack.id),
        "credit_checkout_attempt_id": str(checkout_attempt_id),
    }
    params: dict[str, Any] = {
        "mode": "payment",
        "client_reference_id": str(organization.id),
        "line_items": [{"price": pack.stripe_price_id, "quantity": 1}],
        "success_url": f"{settings.frontend_origin.rstrip('/')}/projects?billing=success&organization_id={organization.id}&session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{settings.frontend_origin.rstrip('/')}/projects?billing=cancelled&organization_id={organization.id}",
        "metadata": metadata,
    }
    if customer_id:
        params["customer"] = customer_id
    else:
        params["customer_email"] = customer_email
    result = await client().v1.checkout.sessions.create_async(
        params,
        options={"idempotency_key": idempotency_key},
    )
    return as_dict(result)


async def retrieve_checkout_session(checkout_session_id: str) -> dict[str, Any]:
    return as_dict(await client().v1.checkout.sessions.retrieve_async(checkout_session_id))


async def expire_checkout_session(checkout_session_id: str) -> dict[str, Any]:
    return as_dict(await client().v1.checkout.sessions.expire_async(checkout_session_id))


async def create_portal_session(*, customer_id: str) -> dict[str, Any]:
    params: dict[str, Any] = {
        "customer": customer_id,
        "return_url": f"{settings.frontend_origin.rstrip('/')}/projects",
    }
    if settings.stripe_portal_configuration_id:
        params["configuration"] = settings.stripe_portal_configuration_id
    stripe_client = client()
    result = as_dict(await stripe_client.v1.billing_portal.sessions.create_async(params))
    configuration_id = stripe_id(result.get("configuration"))
    if not configuration_id:
        raise BillingReconciliationError(
            "Stripe portal session does not identify its configuration"
        )
    configuration = as_dict(
        await stripe_client.v1.billing_portal.configurations.retrieve_async(
            configuration_id
        )
    )
    cancellation = as_dict(
        as_dict(configuration.get("features") or {}).get("subscription_cancel") or {}
    )
    if cancellation.get("enabled") and cancellation.get("mode") != "at_period_end":
        raise BillingReconciliationError(
            "Stripe portal cancellation must be configured for the end of the billing period"
        )
    return result


async def schedule_subscription_cancellation(subscription_id: str) -> dict[str, Any]:
    """Stop renewal while preserving the subscription through its paid period."""

    return as_dict(await client().v1.subscriptions.update_async(
        subscription_id,
        {"cancel_at_period_end": True},
    ))


async def retrieve_subscription(subscription_id: str) -> dict[str, Any]:
    return as_dict(await client().v1.subscriptions.retrieve_async(subscription_id))


async def update_subscription_seats(
    subscription_id: str,
    *,
    item_id: str,
    price_id: str,
    seats: int,
    increase: bool,
    idempotency_key: str,
) -> dict[str, Any]:
    """Change the paid editor seats on a per-editor subscription.

    Added seats are charged pro rata on the next invoice.  Removed seats stop
    being charged from the next renewal; the current period is not refunded.
    """
    return as_dict(await client().v1.subscriptions.update_async(
        subscription_id,
        {
            "items": [{"id": item_id, "price": price_id, "quantity": seats}],
            "proration_behavior": "create_prorations" if increase else "none",
        },
        options={"idempotency_key": idempotency_key},
    ))


def subscription_plan_item(data: dict[str, Any], price_ids: set[str]) -> dict[str, Any] | None:
    """Return the subscription item that carries a Costruct plan price."""
    for raw_item in (data.get("items") or {}).get("data") or []:
        item = as_dict(raw_item)
        if stripe_id(item.get("price")) in price_ids:
            return item
    return None


def construct_webhook_event(payload: bytes, signature: str) -> dict[str, Any]:
    require_stripe_configuration()
    try:
        return as_dict(stripe.Webhook.construct_event(
            payload,
            signature,
            settings.stripe_webhook_secret or "",
            api_key=settings.stripe_secret_key,
        ))
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_stripe_signature"}) from exc


def from_unix(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def aware_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def stripe_id(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("id") or "") or None
    if value is not None and hasattr(value, "id"):
        return str(value.id)
    return None


async def catalog_price_for(
    session: AsyncSession,
    price_id: str | None,
    *,
    mode: str,
) -> SubscriptionPrice | None:
    """Resolve any current or legacy Costruct price by its Stripe Price ID."""
    if not price_id:
        return None
    return await session.scalar(select(SubscriptionPrice).where(
        SubscriptionPrice.mode == mode,
        SubscriptionPrice.stripe_price_id == price_id,
    ))


async def subscription_price_and_period(
    session: AsyncSession,
    data: dict[str, Any],
    *,
    mode: str,
) -> tuple[SubscriptionPrice | None, datetime | None, datetime | None, int]:
    """Return the Costruct plan price, paid period, and seat quantity."""
    items = [as_dict(item) for item in (data.get("items") or {}).get("data") or []]
    price_ids = [price_id for price_id in (stripe_id(item.get("price")) for item in items) if price_id]
    matches = list(await session.scalars(select(SubscriptionPrice).where(
        SubscriptionPrice.mode == mode,
        SubscriptionPrice.stripe_price_id.in_(price_ids),
    ))) if price_ids else []
    if len(matches) > 1:
        raise BillingReconciliationError("Stripe subscription contains more than one Costruct plan price")
    price = matches[0] if matches else None
    plan_item = subscription_plan_item(data, {price.stripe_price_id}) if price else None
    period_starts: list[int] = []
    period_ends: list[int] = []
    for item in [plan_item] if plan_item else items:
        if item.get("current_period_start"):
            period_starts.append(int(item["current_period_start"]))
        if item.get("current_period_end"):
            period_ends.append(int(item["current_period_end"]))
    if data.get("current_period_end"):
        period_ends.append(int(data["current_period_end"]))
    if data.get("current_period_start"):
        period_starts.append(int(data["current_period_start"]))
    try:
        quantity = max(1, int((plan_item or {}).get("quantity") or 1))
    except (TypeError, ValueError):
        quantity = 1
    period_start = from_unix(min(period_starts)) if period_starts else None
    period_end = from_unix(max(period_ends)) if period_ends else None
    return price, period_start, period_end, quantity


async def resolve_organization(
    session: AsyncSession,
    data: dict[str, Any],
    *,
    livemode: bool,
) -> tuple[Organization, OrganizationSubscription | None]:
    metadata = as_dict(data.get("metadata") or {})
    organization_id = metadata.get("organization_id")
    requested_organization_id: UUID | None = None
    if organization_id:
        try:
            requested_organization_id = UUID(str(organization_id))
        except ValueError:
            requested_organization_id = None
    subscription_id = stripe_id(data.get("subscription")) or (
        str(data.get("id")) if str(data.get("object") or "") == "subscription" else None
    )
    customer_id = stripe_id(data.get("customer"))
    mode = "live" if livemode else "test"
    identifier_predicates = []
    if subscription_id:
        identifier_predicates.append(
            OrganizationSubscription.stripe_subscription_id == subscription_id
        )
    if customer_id:
        identifier_predicates.append(
            OrganizationSubscription.stripe_customer_id == customer_id
        )

    # The organisation is the billing serialization boundary. Resolve an
    # identifier-only event without locks first, then always lock the
    # organisation before locking its subscription row. This keeps checkout
    # return recovery and webhook processing on one deadlock-safe lock order.
    resolved_organization_id = requested_organization_id
    if resolved_organization_id is None and identifier_predicates:
        candidate_ids = set(await session.scalars(
            select(OrganizationSubscription.organization_id).where(
                OrganizationSubscription.mode == mode,
                or_(*identifier_predicates),
            )
        ))
        if len(candidate_ids) > 1:
            raise BillingReconciliationError("Stripe identifiers conflict across organisations")
        resolved_organization_id = next(iter(candidate_ids), None)

    organization = None
    if resolved_organization_id is not None:
        organization = await session.scalar(
            select(Organization)
            .where(Organization.id == resolved_organization_id)
            .with_for_update()
        )

    local_subscription = None
    if identifier_predicates:
        matching_subscriptions = list(await session.scalars(
            select(OrganizationSubscription)
            .where(
                OrganizationSubscription.mode == mode,
                or_(*identifier_predicates),
            )
            .with_for_update()
        ))
        matching_organization_ids = {item.organization_id for item in matching_subscriptions}
        if len(matching_organization_ids) > 1:
            raise BillingReconciliationError("Stripe identifiers conflict across organisations")
        local_subscription = matching_subscriptions[0] if matching_subscriptions else None
    if not organization:
        raise BillingReconciliationError("Stripe event does not identify a known organisation")
    if local_subscription and local_subscription.organization_id != organization.id:
        raise BillingReconciliationError("Stripe identifiers conflict with organisation metadata")
    return organization, local_subscription


async def local_subscription_for(
    session: AsyncSession,
    organization: Organization,
    *,
    livemode: bool,
) -> OrganizationSubscription:
    mode = "live" if livemode else "test"
    item = await session.scalar(
        select(OrganizationSubscription)
        .where(OrganizationSubscription.organization_id == organization.id)
        .with_for_update()
    )
    if item and item.mode != mode:
        raise BillingReconciliationError("Stripe event mode conflicts with existing subscription state")
    if not item:
        item = OrganizationSubscription(
            organization_id=organization.id,
            mode=mode,
            plan_key="team",
            status="checkout_completed",
        )
        session.add(item)
        await session.flush()
    return item


async def local_credit_checkout_attempt_for(
    session: AsyncSession,
    organization: Organization,
    metadata: dict[str, Any],
    data: dict[str, Any],
    *,
    livemode: bool,
) -> CreditCheckoutAttempt | None:
    """Lock and validate a durable credit attempt after its organisation lock."""

    raw_attempt_id = str(metadata.get("credit_checkout_attempt_id") or "")
    attempt_id: UUID | None = None
    if raw_attempt_id:
        try:
            attempt_id = UUID(raw_attempt_id)
        except ValueError as exc:
            raise BillingReconciliationError(
                "Credit checkout has an invalid attempt identity"
            ) from exc
    checkout_session_id = str(data.get("id") or "")
    mode = "live" if livemode else "test"
    attempt = None
    if attempt_id:
        attempt = await session.scalar(
            select(CreditCheckoutAttempt)
            .where(
                CreditCheckoutAttempt.id == attempt_id,
                CreditCheckoutAttempt.organization_id == organization.id,
                CreditCheckoutAttempt.mode == mode,
            )
            .with_for_update()
        )
        if not attempt:
            raise BillingReconciliationError(
                "Credit checkout references an unknown attempt"
            )
    elif checkout_session_id:
        attempt = await session.scalar(
            select(CreditCheckoutAttempt)
            .where(
                CreditCheckoutAttempt.organization_id == organization.id,
                CreditCheckoutAttempt.mode == mode,
                CreditCheckoutAttempt.stripe_checkout_session_id == checkout_session_id,
            )
            .with_for_update()
        )
    if not attempt:
        # Legacy credit checkouts predate durable attempt metadata. They remain
        # reconcilable through the credit transaction's unique session reference.
        return None
    raw_pack_id = str(metadata.get("credit_pack_id") or "")
    if raw_pack_id and raw_pack_id != str(attempt.credit_pack_id):
        raise BillingReconciliationError(
            "Credit checkout pack conflicts with its local attempt"
        )
    if (
        attempt.stripe_checkout_session_id
        and checkout_session_id
        and attempt.stripe_checkout_session_id != checkout_session_id
    ):
        raise BillingReconciliationError(
            "Credit checkout session conflicts with its local attempt"
        )
    if checkout_session_id:
        attempt.stripe_checkout_session_id = checkout_session_id
    return attempt


def apply_effective_plan(
    organization: Organization,
    status: str,
    plan_key: str,
    deployment_type: str = "hosted",
) -> None:
    """Update the underlying billed plan without disturbing an entitlement override.

    Only a Costruct-hosted subscription changes hosted workspace capacity.  A
    self-hosted subscription buys a production licence instead, recorded in
    ``SelfHostedLicence``.
    """
    # Compatibility for pre-migration rows and fixtures. The migration converts
    # these legacy manual plans into explicit overrides.
    if organization.plan_source == "manual" and not organization.entitlement_override_plan_key:
        return
    if deployment_type != "hosted":
        organization.plan_source = "system"
        organization.plan_key = "free"
        return
    organization.plan_source = "stripe"
    organization.plan_key = plan_key if status in ENTITLED_STATUSES else "free"


async def sync_self_hosted_licence(
    session: AsyncSession,
    organization: Organization,
    item: OrganizationSubscription,
    *,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
) -> SelfHostedLicence | None:
    """Create or update the durable production licence for a self-hosted subscription.

    Called with the organisation already locked, so webhook retries, duplicate
    deliveries, and the checkout return page converge on one licence row per
    Stripe subscription.  Coverage only ever extends for a paid period and is
    kept, never shortened, when the subscription lapses.
    """
    if item.deployment_type != "self_hosted" or not item.stripe_subscription_id:
        return None
    licence = await session.scalar(
        select(SelfHostedLicence)
        .where(
            SelfHostedLicence.mode == item.mode,
            SelfHostedLicence.stripe_subscription_id == item.stripe_subscription_id,
        )
        .with_for_update()
    )
    entitled = item.status in ENTITLED_STATUSES
    if licence is None:
        if not entitled:
            return None
        licence = SelfHostedLicence(
            organization_id=organization.id,
            mode=item.mode,
            source="stripe",
            plan_key=item.plan_key,
            billing_cycle=item.billing_cycle,
            status="active",
            stripe_subscription_id=item.stripe_subscription_id,
            stripe_price_id=item.stripe_price_id or "",
            catalog_version=item.catalog_version or "",
            paid_period_start=period_start or datetime.now(timezone.utc),
            last_covered_release=settings.costruct_release,
        )
        session.add(licence)
    elif licence.organization_id != organization.id:
        raise BillingReconciliationError("Self-hosted licence belongs to another organisation")

    tier = await session.scalar(select(SubscriptionTier).where(
        SubscriptionTier.ref_name == item.plan_key,
        SubscriptionTier.mode == item.mode,
    ))
    if entitled:
        licence.status = "active"
        licence.lapsed_at = None
        licence.plan_key = item.plan_key
        licence.billing_cycle = item.billing_cycle
        licence.stripe_price_id = item.stripe_price_id or licence.stripe_price_id
        licence.catalog_version = item.catalog_version or licence.catalog_version
        # A paid self-hosted licence covers exactly the editor seats bought.
        licence.editor_allowance = (
            int(item.seat_quantity) if item.seat_quantity is not None
            else int(tier.included_editor_seats) if tier else licence.editor_allowance
        )
        if item.status in LICENCE_COVERAGE_STATUSES and period_end is not None:
            covered = aware_datetime(licence.updates_covered_until)
            if covered is None or period_end > covered:
                licence.updates_covered_until = period_end
            if settings.costruct_release:
                licence.last_covered_release = settings.costruct_release
    elif licence.status == "active":
        licence.status = "lapsed"
        licence.lapsed_at = datetime.now(timezone.utc)
    await session.flush()
    return licence


async def grant_checkout_credit_once(
    session: AsyncSession,
    organization: Organization,
    metadata: dict[str, Any],
    data: dict[str, Any],
    *,
    livemode: bool,
) -> bool:
    try:
        pack_id = UUID(str(metadata.get("credit_pack_id") or ""))
    except ValueError as exc:
        raise BillingReconciliationError("Credit checkout is missing its pack identity") from exc
    reference_id = str(data.get("id") or "")
    if not reference_id:
        raise BillingReconciliationError("Credit checkout is missing its session identity")
    # Serialize checkout credit grants on the organisation. Stripe can emit a
    # paid completion event while the return page performs the same recovery.
    await session.scalar(
        select(Organization.id)
        .where(Organization.id == organization.id)
        .with_for_update()
    )
    existing = await session.scalar(select(CreditTransaction.id).where(
        CreditTransaction.organization_id == organization.id,
        CreditTransaction.transaction_type == "purchase",
        CreditTransaction.reference_id == reference_id,
    ))
    if existing:
        return False
    pack = await session.scalar(select(CreditPack).where(
        CreditPack.id == pack_id,
        CreditPack.mode == ("live" if livemode else "test"),
        CreditPack.is_active.is_(True),
    ))
    if not pack:
        raise BillingReconciliationError("Credit checkout references an unavailable pack")
    balance = await session.scalar(select(CreditBalance).where(
        CreditBalance.organization_id == organization.id,
    ).with_for_update())
    if not balance:
        balance = CreditBalance(organization_id=organization.id)
        session.add(balance)
        await session.flush()
    balance.balance += pack.credit_amount_usd
    balance.lifetime_purchased += pack.credit_amount_usd
    session.add(CreditTransaction(
        organization_id=organization.id,
        transaction_type="purchase",
        amount=pack.credit_amount_usd,
        balance_after=balance.balance,
        description=f"{pack.name} purchase",
        reference_id=reference_id,
        metadata_values={"credit_pack_id": str(pack.id), "stripe_mode": pack.mode},
    ))
    return True


async def apply_checkout_event(
    session: AsyncSession,
    event: dict[str, Any],
    data: dict[str, Any],
) -> str:
    livemode = bool(event.get("livemode"))
    organization, existing = await resolve_organization(session, data, livemode=livemode)
    metadata = as_dict(data.get("metadata") or {})
    payment_status = str(data.get("payment_status") or "")
    payment_confirmed = payment_status in {"paid", "no_payment_required"}
    event_time = from_unix(event.get("created")) or datetime.now(timezone.utc)
    if metadata.get("checkout_kind") == "credits":
        attempt = await local_credit_checkout_attempt_for(
            session,
            organization,
            metadata,
            data,
            livemode=livemode,
        )
        if attempt:
            last_event_at = aware_datetime(attempt.last_event_created_at)
            if last_event_at and event_time < last_event_at:
                return "ignored"
    if metadata.get("credit_pack_id") and payment_confirmed:
        await grant_checkout_credit_once(
            session,
            organization,
            metadata,
            data,
            livemode=livemode,
        )
    if metadata.get("checkout_kind") == "credits":
        if attempt:
            attempt.status = (
                "checkout_completed" if payment_confirmed else "checkout_payment_pending"
            )
            if payment_confirmed:
                attempt.checkout_expires_at = None
            else:
                attempt.checkout_expires_at = from_unix(data.get("expires_at"))
            attempt.last_event_created_at = event_time
        return "succeeded" if payment_confirmed else "ignored"
    item = existing or await local_subscription_for(session, organization, livemode=livemode)
    last_event_at = aware_datetime(item.last_event_created_at)
    if last_event_at and event_time < last_event_at:
        return "ignored"
    item.status = "active" if payment_confirmed else "checkout_completed"
    item.stripe_checkout_session_id = str(data.get("id") or "") or item.stripe_checkout_session_id
    if payment_confirmed:
        item.checkout_expires_at = None
    item.stripe_customer_id = stripe_id(data.get("customer")) or item.stripe_customer_id
    item.stripe_subscription_id = stripe_id(data.get("subscription")) or item.stripe_subscription_id
    price = await checkout_price_for(session, item, metadata, mode="live" if livemode else "test")
    if price.stripe_price_id != item.stripe_price_id or price.pricing_unit != "editor":
        # The seats recorded at checkout belong to the recorded price only.
        item.seat_quantity = None if price.pricing_unit != "editor" else (item.seat_quantity or 1)
    item.plan_key = price.plan_key
    item.deployment_type = price.deployment_type
    item.billing_cycle = price.billing_cycle
    item.catalog_version = price.catalog_version
    item.stripe_price_id = price.stripe_price_id
    item.last_event_created_at = event_time
    item.last_synced_at = datetime.now(timezone.utc)
    apply_effective_plan(organization, item.status, item.plan_key, item.deployment_type)
    if payment_confirmed:
        await sync_self_hosted_licence(session, organization, item)
    return "succeeded"


async def checkout_price_for(
    session: AsyncSession,
    item: OrganizationSubscription,
    metadata: dict[str, Any],
    *,
    mode: str,
) -> SubscriptionPrice:
    """Return the exact price this organisation was sent to Checkout with.

    The Stripe Price ID is recorded locally when Costruct creates the Checkout
    Session.  Session metadata is only cross-checked; it can never select a
    different plan or deployment.  Checkouts created before price recording
    fall back to the legacy Pro/Team hosted prices they could have used.
    """
    price = await catalog_price_for(session, item.stripe_price_id, mode=mode)
    # Checkouts created before deployment pricing carry no catalogue version
    # and could only sell the legacy hosted Pro/Team prices; their recorded
    # price may belong to an earlier, ended subscription.
    created_before_price_recording = not metadata.get("catalog_version") and (
        price is None or price.catalog_version == LEGACY_PRICE_CATALOG_VERSION
    )
    if created_before_price_recording:
        plan_key = str(metadata.get("plan_key") or item.plan_key)
        billing_cycle = str(metadata.get("billing_cycle") or item.billing_cycle)
        legacy = list(await session.scalars(select(SubscriptionPrice).where(
            SubscriptionPrice.mode == mode,
            SubscriptionPrice.plan_key == plan_key,
            SubscriptionPrice.billing_cycle == billing_cycle,
            SubscriptionPrice.deployment_type == "hosted",
            SubscriptionPrice.catalog_version == LEGACY_PRICE_CATALOG_VERSION,
            SubscriptionPrice.stripe_price_id != "",
        )))
        if len(legacy) != 1:
            raise BillingReconciliationError("Subscription checkout references an unavailable price")
        return legacy[0]
    if price is None:
        raise BillingReconciliationError("Subscription checkout references an unavailable price")
    for field_name in ("plan_key", "deployment_type", "billing_cycle"):
        claimed = metadata.get(field_name)
        if claimed and str(claimed) != str(getattr(price, field_name)):
            raise BillingReconciliationError("Checkout metadata conflicts with its recorded price")
    return price


async def apply_checkout_failure(
    session: AsyncSession,
    event: dict[str, Any],
    data: dict[str, Any],
    *,
    status: str,
) -> str:
    livemode = bool(event.get("livemode"))
    organization, existing = await resolve_organization(session, data, livemode=livemode)
    metadata = as_dict(data.get("metadata") or {})
    if metadata.get("checkout_kind") == "credits":
        attempt = await local_credit_checkout_attempt_for(
            session,
            organization,
            metadata,
            data,
            livemode=livemode,
        )
        if not attempt:
            return "ignored"
        event_time = from_unix(event.get("created")) or datetime.now(timezone.utc)
        last_event_at = aware_datetime(attempt.last_event_created_at)
        if last_event_at and event_time < last_event_at:
            return "ignored"
        attempt.status = status
        attempt.checkout_expires_at = from_unix(data.get("expires_at"))
        attempt.last_event_created_at = event_time
        return "succeeded"
    item = existing or await local_subscription_for(session, organization, livemode=livemode)
    event_time = from_unix(event.get("created")) or datetime.now(timezone.utc)
    last_event_at = aware_datetime(item.last_event_created_at)
    if last_event_at and event_time < last_event_at:
        return "ignored"
    item.status = status
    item.stripe_checkout_session_id = str(data.get("id") or "") or item.stripe_checkout_session_id
    item.checkout_expires_at = from_unix(data.get("expires_at"))
    item.last_event_created_at = event_time
    item.last_synced_at = datetime.now(timezone.utc)
    apply_effective_plan(organization, item.status, item.plan_key, item.deployment_type)
    return "succeeded"


async def apply_subscription_state(
    session: AsyncSession,
    event: dict[str, Any],
    data: dict[str, Any],
) -> str:
    livemode = bool(event.get("livemode"))
    organization, existing = await resolve_organization(session, data, livemode=livemode)
    item = existing or await local_subscription_for(session, organization, livemode=livemode)
    event_time = from_unix(event.get("created")) or datetime.now(timezone.utc)
    last_event_at = aware_datetime(item.last_event_created_at)
    if last_event_at and event_time < last_event_at:
        return "ignored"
    mode = "live" if livemode else "test"
    price, period_start, period_end, quantity = await subscription_price_and_period(session, data, mode=mode)
    if not price:
        raise BillingReconciliationError("Stripe subscription does not contain a configured Costruct plan price")
    subscription_id = str(data.get("id") or "") or item.stripe_subscription_id
    if (
        item.deployment_type == "self_hosted"
        and item.stripe_subscription_id
        and subscription_id != item.stripe_subscription_id
    ):
        # Lapse the previous licence so its coverage boundary is preserved
        # before this organisation's subscription row points elsewhere.
        item.status = "canceled"
        await sync_self_hosted_licence(session, organization, item)
    item.status = str(data.get("status") or "unknown")
    item.stripe_subscription_id = subscription_id
    item.stripe_customer_id = stripe_id(data.get("customer")) or item.stripe_customer_id
    item.stripe_price_id = price.stripe_price_id
    item.plan_key = price.plan_key
    item.deployment_type = price.deployment_type
    item.catalog_version = price.catalog_version
    item.billing_cycle = price.billing_cycle
    # Stripe's quantity is the source of truth for paid editor seats.
    item.seat_quantity = quantity if price.pricing_unit == "editor" else None
    item.cancel_at_period_end = bool(data.get("cancel_at_period_end"))
    item.current_period_end = period_end
    item.last_event_created_at = event_time
    item.last_synced_at = datetime.now(timezone.utc)
    apply_effective_plan(organization, item.status, item.plan_key, item.deployment_type)
    await sync_self_hosted_licence(
        session, organization, item, period_start=period_start, period_end=period_end,
    )
    return "succeeded"


async def reconcile_event(session: AsyncSession, event: dict[str, Any]) -> str:
    event_type = str(event.get("type") or "")
    if event_type not in SUPPORTED_EVENTS:
        return "ignored"
    data = as_dict((event.get("data") or {}).get("object") or {})
    if event_type == "checkout.session.expired":
        return await apply_checkout_failure(session, event, data, status="checkout_expired")
    if event_type == "checkout.session.async_payment_failed":
        return await apply_checkout_failure(session, event, data, status="checkout_failed")
    if event_type.startswith("checkout.session"):
        return await apply_checkout_event(session, event, data)
    subscription_id = str(data.get("id") or "")
    if not subscription_id:
        raise BillingReconciliationError("Subscription webhook is missing an object ID")
    # Stripe does not guarantee event ordering. Fetching the current resource
    # makes a delayed update converge on present provider state.
    current = await retrieve_subscription(subscription_id)
    return await apply_subscription_state(session, event, current)


async def acquire_webhook_record(
    session: AsyncSession,
    event: dict[str, Any],
    payload: bytes,
) -> tuple[BillingWebhookEvent, bool]:
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    created_at = from_unix(event.get("created"))
    if not event_id or not event_type or not created_at:
        raise HTTPException(status_code=400, detail={"code": "invalid_stripe_event"})
    livemode = bool(event.get("livemode"))
    existing = await session.scalar(
        select(BillingWebhookEvent)
        .where(
            BillingWebhookEvent.livemode == livemode,
            BillingWebhookEvent.provider_event_id == event_id,
        )
        .with_for_update()
    )
    if existing:
        if existing.status in {"succeeded", "ignored", "rejected"}:
            return existing, True
        if (
            existing.status == "processing"
            and existing.updated_at
            and existing.updated_at.replace(tzinfo=existing.updated_at.tzinfo or timezone.utc)
            > datetime.now(timezone.utc) - timedelta(minutes=5)
        ):
            return existing, True
        existing.status = "processing"
        existing.attempt_count += 1
        existing.last_error = ""
        return existing, False
    data = as_dict((event.get("data") or {}).get("object") or {})
    record = BillingWebhookEvent(
        provider_event_id=event_id,
        event_type=event_type,
        object_id=str(data.get("id") or ""),
        livemode=livemode,
        payload_sha256=hashlib.sha256(payload).hexdigest(),
        event_created_at=created_at,
        status="processing",
    )
    try:
        async with session.begin_nested():
            session.add(record)
            await session.flush()
    except IntegrityError:
        record = await session.scalar(
            select(BillingWebhookEvent)
            .where(
                BillingWebhookEvent.livemode == livemode,
                BillingWebhookEvent.provider_event_id == event_id,
            )
            .with_for_update()
        )
        if not record:
            raise
        if record.status in {"succeeded", "ignored", "rejected"}:
            return record, True
        record.status = "processing"
        record.attempt_count += 1
        record.last_error = ""
    return record, False


async def process_webhook(session: AsyncSession, event: dict[str, Any], payload: bytes) -> dict[str, Any]:
    record, duplicate = await acquire_webhook_record(session, event, payload)
    if duplicate:
        await session.commit()
        return {"received": True, "duplicate": True, "status": record.status}
    # Persist the idempotency claim before touching entitlement state. A crash
    # leaves a stale processing row that becomes retryable after five minutes.
    await session.commit()
    record_id = record.id
    expected_livemode = stripe_mode_is_live()
    if record.livemode != expected_livemode:
        record.status = "rejected"
        record.last_error = "Webhook livemode does not match configured Stripe mode"
        record.processed_at = datetime.now(timezone.utc)
        await session.commit()
        raise HTTPException(status_code=400, detail={"code": "stripe_mode_mismatch"})
    try:
        record.status = await reconcile_event(session, event)
        record.processed_at = datetime.now(timezone.utc)
        await session.commit()
        return {"received": True, "duplicate": False, "status": record.status}
    except Exception as exc:
        logger.exception("Stripe webhook reconciliation failed: event_id=%s", record.provider_event_id)
        await session.rollback()
        record = await session.scalar(select(BillingWebhookEvent).where(BillingWebhookEvent.id == record_id))
        if record:
            record.status = "failed"
            record.last_error = str(exc)[:4000]
            record.processed_at = datetime.now(timezone.utc)
            await session.commit()
        raise HTTPException(status_code=500, detail={"code": "billing_reconciliation_failed"}) from exc


async def sync_manual_licence(session: AsyncSession, organization: Organization) -> SelfHostedLicence | None:
    """Mirror a platform administrator's self-hosted override as a licence row.

    Manual licences cover Enterprise or negotiated self-hosted contracts.  An
    override's expiry is its update-coverage boundary; removing or replacing
    the override lapses the licence without erasing what it already covered.
    """
    licence = await session.scalar(
        select(SelfHostedLicence)
        .where(
            SelfHostedLicence.organization_id == organization.id,
            SelfHostedLicence.source == "manual",
        )
        .with_for_update()
    )
    now = datetime.now(timezone.utc)
    granted = bool(
        organization.entitlement_override_plan_key
        and organization.entitlement_override_plan_key != "free"
        and organization.entitlement_override_deployment_type == "self_hosted"
    )
    if granted:
        plan_key = str(organization.entitlement_override_plan_key)
        tier = await session.scalar(select(SubscriptionTier).where(
            SubscriptionTier.ref_name == plan_key,
            SubscriptionTier.mode == settings.stripe_mode,
        ))
        if licence is None:
            licence = SelfHostedLicence(
                organization_id=organization.id,
                mode=settings.stripe_mode,
                source="manual",
                stripe_subscription_id=None,
                paid_period_start=now,
            )
            session.add(licence)
        licence.plan_key = plan_key
        licence.billing_cycle = ""
        licence.editor_allowance = (
            # Team and Enterprise manual licences cover the editors agreed in
            # the contract rather than a plan cap.
            None if plan_key in {"team", "enterprise"} or tier is None else int(tier.included_editor_seats)
        )
        licence.status = "active"
        licence.lapsed_at = None
        licence.updates_covered_until = aware_datetime(organization.entitlement_override_expires_at)
        if settings.costruct_release:
            licence.last_covered_release = settings.costruct_release
    elif licence is not None and licence.status == "active":
        covered = aware_datetime(licence.updates_covered_until)
        licence.updates_covered_until = now if covered is None or covered > now else covered
        licence.status = "lapsed"
        licence.lapsed_at = now
    await session.flush()
    return licence
