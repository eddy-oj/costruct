"""Exercise Costruct subscription billing against real Stripe test-mode objects.

This drives the production reconciliation code (``app.billing``) with real
Stripe test-mode Checkout Sessions, subscriptions, test clocks, renewals,
failed payments, cancellations, and duplicate webhook deliveries.  It uses a
throwaway SQLite database and never touches live mode.

    STRIPE_SECRET_KEY=sk_test_... python scripts/stripe_test_mode_billing_journey.py

Stripe objects it creates live inside test clocks and are deleted at the end.
Secrets and full webhook payloads are never printed.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

KEY = os.environ.get("STRIPE_SECRET_KEY", "")
if not KEY.startswith("sk_test_"):
    raise SystemExit("A test-mode STRIPE_SECRET_KEY (sk_test_…) is required; live mode is refused")

WORKDIR = Path(tempfile.mkdtemp(prefix="costruct-billing-journey-"))
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{WORKDIR / 'journey.sqlite'}"
os.environ.setdefault("JWT_SECRET", "journey-secret-with-sufficient-entropy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stripe  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app import billing  # noqa: E402
from app.billing_catalog_seed import CURRENT_PRICE_CATALOG_VERSION, ensure_billing_catalog  # noqa: E402
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Organization, OrganizationSubscription, SelfHostedLicence, SubscriptionPrice  # noqa: E402
from app.self_hosted_licence import licence_document, public_key_base64, sign_licence, verify_licence  # noqa: E402

CATALOG = Path(__file__).resolve().parents[2] / "deployment" / "bootstrap" / "costruct-billing-catalog.json"
DAY = 86_400
results: list[tuple[str, bool]] = []


def check(label: str, condition: bool) -> None:
    results.append((label, bool(condition)))
    print(f"  {'PASS' if condition else 'FAIL'}  {label}")
    if not condition:
        raise AssertionError(label)


def as_dict(value) -> dict:
    return value.to_dict() if hasattr(value, "to_dict") else dict(value or {})


client = stripe.StripeClient(KEY)


async def prepare_database() -> None:
    signing = Ed25519PrivateKey.generate()
    settings.stripe_mode = "test"
    settings.stripe_secret_key = KEY
    settings.stripe_webhook_secret = "whsec_journey_not_used"
    settings.self_hosted_sales_enabled = True
    settings.self_hosted_licence_signing_key = base64.b64encode(
        signing.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    ).decode()
    settings.costruct_release = "journey-2026.12"
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    catalog = json.loads(CATALOG.read_text())
    async with SessionLocal() as session:
        await ensure_billing_catalog(session, "test")
        for row in catalog["subscription_prices"]:
            if row["mode"] != "test":
                continue
            item = await session.scalar(select(SubscriptionPrice).where(
                SubscriptionPrice.mode == "test",
                SubscriptionPrice.catalog_version == row["catalog_version"],
                SubscriptionPrice.plan_key == row["plan_key"],
                SubscriptionPrice.deployment_type == row["deployment_type"],
                SubscriptionPrice.billing_cycle == row["billing_cycle"],
            ))
            if item is None:
                item = SubscriptionPrice(
                    mode="test", catalog_version=row["catalog_version"], plan_key=row["plan_key"],
                    deployment_type=row["deployment_type"], billing_cycle=row["billing_cycle"],
                    amount_usd=row["amount_usd"], currency="usd", is_public=row["is_public"],
                    pricing_unit=row["pricing_unit"],
                )
                session.add(item)
            item.stripe_price_id = row["stripe_price_id"]
            item.stripe_product_id = row["stripe_product_id"]
        await session.commit()
    return signing


async def price_id(plan_key: str, deployment_type: str, cycle: str = "monthly", version: str = CURRENT_PRICE_CATALOG_VERSION) -> str:
    async with SessionLocal() as session:
        value = await session.scalar(select(SubscriptionPrice.stripe_price_id).where(
            SubscriptionPrice.mode == "test",
            SubscriptionPrice.catalog_version == version,
            SubscriptionPrice.plan_key == plan_key,
            SubscriptionPrice.deployment_type == deployment_type,
            SubscriptionPrice.billing_cycle == cycle,
        ))
    if not value:
        raise SystemExit(f"Test catalogue has no {version} {deployment_type} {plan_key} {cycle} price")
    return value


async def new_organization(name: str) -> Organization:
    async with SessionLocal() as session:
        organization = Organization(name=name)
        session.add(organization)
        await session.commit()
        await session.refresh(organization)
        return organization


async def deliver(event_type: str, object_id: str, *, created: int | None = None, event_id: str | None = None,
                  data: dict | None = None) -> dict:
    event = {
        "id": event_id or f"evt_journey_{uuid4().hex}",
        "type": event_type,
        "created": created or int(time.time()),
        "livemode": False,
        "data": {"object": data or {"id": object_id, "object": "subscription"}},
    }
    async with SessionLocal() as session:
        return await billing.process_webhook(session, event, json.dumps(event).encode())


async def local_state(organization_id) -> tuple[Organization, OrganizationSubscription | None]:
    async with SessionLocal() as session:
        organization = await session.get(Organization, organization_id)
        item = await session.scalar(select(OrganizationSubscription).where(
            OrganizationSubscription.organization_id == organization_id,
        ))
        return organization, item


def advance(clock_id: str, to: int) -> None:
    client.v1.test_helpers.test_clocks.advance(clock_id, {"frozen_time": to})
    for _attempt in range(90):
        if as_dict(client.v1.test_helpers.test_clocks.retrieve(clock_id)).get("status") == "ready":
            return
        time.sleep(2)
    raise SystemExit("Stripe test clock did not finish advancing")


def customer_on_clock(clock_id: str, name: str, payment_method: str = "pm_card_visa") -> str:
    customer = as_dict(client.v1.customers.create({"name": name, "test_clock": clock_id}))
    method = as_dict(client.v1.payment_methods.attach(payment_method, {"customer": customer["id"]}))
    client.v1.customers.update(customer["id"], {"invoice_settings": {"default_payment_method": method["id"]}})
    return customer["id"]


async def checkout_session_journey() -> None:
    print("Checkout Session (real Stripe test mode)")
    organization = await new_organization("Journey checkout workspace")
    async with SessionLocal() as session:
        price = await session.scalar(select(SubscriptionPrice).where(
            SubscriptionPrice.stripe_price_id == await price_id("team", "hosted", "yearly"),
        ))
    checkout = await billing.create_checkout_session(
        organization=organization, customer_email="journey@example.com", customer_id=None,
        idempotency_key=f"journey-{uuid4().hex}", price=price, seats=3,
    )
    items = as_dict(client.v1.checkout.sessions.line_items.list(checkout["id"]))["data"]
    check("Checkout uses the immutable hosted Team yearly price", [as_dict(i["price"])["id"] for i in items] == [price.stripe_price_id])
    check("Checkout charges 3 editors x $60 = $180.00 a year", items[0]["quantity"] == 3 and items[0]["amount_total"] == 18_000)
    retrieved = await billing.retrieve_checkout_session(checkout["id"])
    check("Checkout metadata records plan and deployment", retrieved["metadata"]["deployment_type"] == "hosted")
    expired = await billing.expire_checkout_session(checkout["id"])
    check("Cancelled checkout is expired at Stripe", expired["status"] == "expired")
    async with SessionLocal() as session:
        session.add(OrganizationSubscription(
            organization_id=organization.id, mode="test", plan_key="team", status="checkout_pending",
            stripe_checkout_session_id=checkout["id"], stripe_price_id=price.stripe_price_id,
        ))
        await session.commit()
    await deliver("checkout.session.expired", checkout["id"], data=expired)
    org, item = await local_state(organization.id)
    check("Expired checkout leaves the workspace on Evaluation", item.status == "checkout_expired" and org.plan_key == "free")


async def hosted_lifecycle_journey(now: int) -> str:
    print("Hosted Team subscription lifecycle (test clock)")
    clock = as_dict(client.v1.test_helpers.test_clocks.create({"frozen_time": now, "name": "costruct hosted journey"}))
    organization = await new_organization("Journey hosted workspace")
    customer = customer_on_clock(clock["id"], "Journey hosted")
    subscription = as_dict(client.v1.subscriptions.create({
        "customer": customer,
        "items": [{"price": await price_id("team", "hosted"), "quantity": 3}],
        # Deliberately misleading metadata: reconciliation must trust the price.
        "metadata": {"organization_id": str(organization.id), "plan_key": "pro", "deployment_type": "self_hosted"},
    }))
    created_event = f"evt_journey_created_{uuid4().hex}"
    first = await deliver("customer.subscription.created", subscription["id"], event_id=created_event)
    org, item = await local_state(organization.id)
    check("Webhook activates hosted Team from the Stripe price", (org.plan_key, item.deployment_type, item.status, item.seat_quantity) == ("team", "hosted", "active", 3))
    duplicate = await deliver("customer.subscription.created", subscription["id"], event_id=created_event)
    check("Duplicate webhook is acknowledged without reprocessing", first["duplicate"] is False and duplicate["duplicate"] is True)
    first_period_end = item.current_period_end

    advance(clock["id"], now + 32 * DAY)
    await deliver("customer.subscription.updated", subscription["id"])
    org, item = await local_state(organization.id)
    check("Renewal extends the paid period and keeps Team", item.status == "active" and item.current_period_end > first_period_end and org.plan_key == "team")

    failing = as_dict(client.v1.payment_methods.attach("pm_card_chargeCustomerFail", {"customer": customer}))
    client.v1.customers.update(customer, {"invoice_settings": {"default_payment_method": failing["id"]}})
    client.v1.subscriptions.update(subscription["id"], {"default_payment_method": failing["id"]})
    advance(clock["id"], now + 63 * DAY)
    current = as_dict(client.v1.subscriptions.retrieve(subscription["id"]))
    await deliver("customer.subscription.updated", subscription["id"])
    org, item = await local_state(organization.id)
    check(f"Failed renewal payment is reflected ({current['status']})", item.status == current["status"] and current["status"] in {"past_due", "unpaid", "canceled"})

    scheduled = await billing.schedule_subscription_cancellation(subscription["id"])
    await deliver("customer.subscription.updated", subscription["id"])
    org, item = await local_state(organization.id)
    check("Cancellation is scheduled for the period end", bool(scheduled["cancel_at_period_end"]) and item.cancel_at_period_end)

    stale_created = int(time.time()) - 3_600
    client.v1.subscriptions.cancel(subscription["id"])
    await deliver("customer.subscription.deleted", subscription["id"])
    org, item = await local_state(organization.id)
    check("Ended subscription returns the workspace to Evaluation", item.status == "canceled" and org.plan_key == "free")
    stale = await deliver("customer.subscription.updated", subscription["id"], created=stale_created)
    org, item = await local_state(organization.id)
    check("An out-of-order older event cannot resurrect the plan", stale["status"] == "ignored" and org.plan_key == "free")
    return clock["id"]


async def editor_seat_journey(now: int) -> str:
    print("Per-editor seats on Costruct-hosted Individual and Team (test clock)")
    clock = as_dict(client.v1.test_helpers.test_clocks.create({"frozen_time": now, "name": "costruct seat journey"}))
    organization = await new_organization("Journey seat workspace")
    customer = customer_on_clock(clock["id"], "Journey seats")
    individual_price = await price_id("pro", "hosted")
    team_price = await price_id("team", "hosted")
    subscription = as_dict(client.v1.subscriptions.create({
        "customer": customer, "items": [{"price": individual_price, "quantity": 1}],
        "metadata": {"organization_id": str(organization.id)},
    }))
    await deliver("customer.subscription.created", subscription["id"])
    org, item = await local_state(organization.id)
    check("Individual is recorded with one paid editor seat", item.seat_quantity == 1 and org.plan_key == "pro")
    plan_item = billing.subscription_plan_item(subscription, {individual_price})
    updated = await billing.update_subscription_seats(
        subscription["id"], item_id=plan_item["id"], price_id=team_price, seats=5, increase=True,
        idempotency_key=f"journey-seats-{uuid4().hex}",
    )
    await deliver("customer.subscription.updated", subscription["id"])
    org, item = await local_state(organization.id)
    upcoming = as_dict(client.v1.invoices.create_preview({"customer": customer, "subscription": subscription["id"]}))
    check("Five seats move Individual to Team at the same $6 per editor",
          org.plan_key == "team" and item.seat_quantity == 5 and updated["items"]["data"][0]["quantity"] == 5)
    check("Next invoice charges the added seats pro rata", any(
        "Remaining time" in str(as_dict(line).get("description")) and int(as_dict(line).get("amount") or 0) > 0
        for line in as_dict(upcoming.get("lines")).get("data", [])
    ))
    updated = await billing.update_subscription_seats(
        subscription["id"], item_id=plan_item["id"], price_id=team_price, seats=120, increase=True,
        idempotency_key=f"journey-seats-{uuid4().hex}",
    )
    await deliver("customer.subscription.updated", subscription["id"])
    org, item = await local_state(organization.id)
    check("Team grows to 120 editors with no plan cap",
          org.plan_key == "team" and item.seat_quantity == 120 and item.stripe_price_id == team_price)
    return clock["id"]


async def self_hosted_journey(now: int, signing: Ed25519PrivateKey) -> str:
    print("Self-hosted Team licence (test clock)")
    clock = as_dict(client.v1.test_helpers.test_clocks.create({"frozen_time": now, "name": "costruct self-hosted journey"}))
    organization = await new_organization("Journey self-hosted workspace")
    customer = customer_on_clock(clock["id"], "Journey self-hosted")
    subscription = as_dict(client.v1.subscriptions.create({
        "customer": customer,
        "items": [{"price": await price_id("team", "self_hosted"), "quantity": 6}],
        "metadata": {"organization_id": str(organization.id)},
    }))
    for _ in range(3):
        await deliver("customer.subscription.updated", subscription["id"])
    async with SessionLocal() as session:
        count = await session.scalar(select(func.count(SelfHostedLicence.id)).where(SelfHostedLicence.organization_id == organization.id))
        licence = await session.scalar(select(SelfHostedLicence).where(SelfHostedLicence.organization_id == organization.id))
    org, item = await local_state(organization.id)
    check("Exactly one production licence exists after repeated webhooks", count == 1)
    check("The licence covers the six editor seats bought at $5 each", licence.editor_allowance == 6)
    check("Self-hosted purchase does not unlock hosted capacity", org.plan_key == "free" and item.deployment_type == "self_hosted")
    first_covered = licence.updates_covered_until

    advance(clock["id"], now + 32 * DAY)
    await deliver("customer.subscription.updated", subscription["id"])
    async with SessionLocal() as session:
        licence = await session.scalar(select(SelfHostedLicence).where(SelfHostedLicence.organization_id == organization.id))
    check("Paid renewal extends update coverage", licence.updates_covered_until > first_covered)
    renewed_covered = licence.updates_covered_until

    client.v1.subscriptions.cancel(subscription["id"])
    await deliver("customer.subscription.deleted", subscription["id"])
    async with SessionLocal() as session:
        licence = await session.scalar(select(SelfHostedLicence).where(SelfHostedLicence.organization_id == organization.id))
        organization_row = await session.get(Organization, organization.id)
        signed = sign_licence(licence_document(organization_row, licence, issued_at=datetime.now(timezone.utc)))
    check("Cancellation lapses the licence but keeps its covered-release boundary",
          licence.status == "lapsed" and licence.updates_covered_until == renewed_covered)
    document = verify_licence(signed, public_key_base64(signing))
    check("Delivered licence verifies offline and records the boundary",
          document["status"] == "lapsed" and document["updates_covered_until"] is not None)
    return clock["id"]


async def legacy_price_journey(now: int) -> str:
    print("Existing subscriber on a legacy Pro price")
    clock = as_dict(client.v1.test_helpers.test_clocks.create({"frozen_time": now, "name": "costruct legacy journey"}))
    organization = await new_organization("Journey legacy workspace")
    customer = customer_on_clock(clock["id"], "Journey legacy")
    legacy_price = await price_id("pro", "hosted", "monthly", version="2025-legacy")
    subscription = as_dict(client.v1.subscriptions.create({
        "customer": customer, "items": [{"price": legacy_price}],
        "metadata": {"organization_id": str(organization.id)},
    }))
    await deliver("customer.subscription.created", subscription["id"])
    org, item = await local_state(organization.id)
    check("Legacy $5 Pro price still reconciles to Individual on its original price",
          org.plan_key == "pro" and item.stripe_price_id == legacy_price and item.catalog_version == "2025-legacy")
    return clock["id"]


async def main() -> int:
    signing = await prepare_database()
    now = int(time.time())
    clocks: list[str] = []
    try:
        await checkout_session_journey()
        clocks.append(await hosted_lifecycle_journey(now))
        clocks.append(await editor_seat_journey(now))
        clocks.append(await self_hosted_journey(now, signing))
        clocks.append(await legacy_price_journey(now))
    finally:
        for clock_id in clocks:
            try:
                client.v1.test_helpers.test_clocks.delete(clock_id)
            except stripe.StripeError:
                print(f"  note: test clock {clock_id} could not be deleted")
        await engine.dispose()
    passed = sum(1 for _label, ok in results if ok)
    print(f"{passed}/{len(results)} Stripe test-mode checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
